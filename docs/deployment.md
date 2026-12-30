# ウシガー デプロイ手順

## 1. 利用サービス

- Database: Supabase
- Backend API: FastAPI を実行できるホスティングサービス
  - 例: Render, Fly.io, Railway など
- Frontend: 静的サイトホスティング
  - 例: Vercel, Netlify, Cloudflare Pages など
- Mail: SendGrid
- Domain/DNS: 独自ドメインを使う場合はドメイン管理サービス

## 2. Supabase

1. 本番で使う Supabase Project を決める。
2. `active_legislators`, `parties`, `districts` など、API が参照するテーブル/ビューが本番データになっていることを確認する。
3. API 用に `SUPABASE_URL` と `SUPABASE_ANON_KEY` を控える。
4. Supabase 側で anon key に不要な更新権限がないことを確認する。

国会質疑データの月次差分更新は GitHub Actions の `Monthly Kokkai Import` で実行する。GitHub Repository Secrets に以下を設定する。

```text
SUPABASE_URL=...
SUPABASE_SECRET_KEY=...
```

`SUPABASE_SECRET_KEY` は GitHub Actions のサーバー側ジョブだけで使い、フロントエンドや公開APIには置かない。Supabase の legacy service_role key を使う場合は、代わりに `SUPABASE_SERVICE_ROLE_KEY` という Secret 名でも動作する。定期実行では、実行日と前回成功日の早い方（日本時間）から180日前までさかのぼる。公開が遅れた会議録や途中失敗分が次回の対象から外れないよう、DB上の最新会議日は起点に使わない。毎月2日を区切りとし、前回成功から2回以上の予定日を越えた場合は前回の取得開始日も含める。通常の月次更新では前回成功日から180日前が起点となり、実行日から約208〜211日分を確認する。成功記録がないときは2023年1月1日から取得する。180日を超えて公開される会議録は別途、開始日を早めて照合する。

- 月次更新は毎月2日午前3時（日本時間、UTCでは毎月1日18時）。公式APIで会議を10件ずつ取得し、次の取得まで最低5秒空ける。対象は現職の議員と院・氏名が一致し、肩書が付かない発言。元職の過去分は削除しない。
- 手動実行は既定で試算のみ。開始日を指定し、対象期間・会議数・発言数・質疑グループ数を確認する。表示件数には登録済みの分も含む。人数制限や180日未満の指定は試算だけに使う。本番書き込みは別途承認を得た後、全員を対象に同じ範囲で行う。旧 next モードは廃止した。
- 会議、発言、質疑グループの順に保存し、すべて保存できた場合だけ成功を記録する。途中で失敗した場合、一部のデータが残ることがある。ログの最後の stage と batch、例外の種類を確認し、原因の解消後に同じ開始日で再試算する。再取り込みでは同じ会議・発言番号の重複を防ぐ。削除はしない。
- 公式側の件数変動、同じ院での氏名重複、記録済みの期間に対する想定外の0件は保存前に停止する。接続障害とサーバー側のエラーは最大4回まで試し、アクセス制限時は再試行しない。実行ログには鍵・接続先・応答本文を残さない。

### 議事録の停止検知

GitHub の実行履歴と停止状態を維持するため、ファイル名は `kokkai-weekly-import.yml` のままとする。再開時に別途、GitHub Actions から独立した監視を毎日午前10時以降（日本時間）に設定し、認証済みの gh が使える端末で `python3 -B scripts/check_kokkai_schedule.py` を実行する（この監視スクリプトは Python 3.9 以上）。既存の週次監視は切り替え時に置き換える。このコードを取り込むだけでは監視設定も更新の有効状態も変わらない。

- 毎月2日午前3時から午前10時までは未開始・実行中を waiting とする。前月の成功や手動試算を今月の成功として扱わない。直近の定期実行が成功なら ok。DBの成功記録も同じ実行に対応するか読み取りで別途確認する。
- 終了コード1なら担当者に通知する。missing は未実行、overdue は未完了、failed は失敗、disabled_inactivity は長期無活動による停止、disabled_manually は手動停止、unavailable は確認不能。想定した停止期間は手動停止の通知だけを区別する。自動再開や再実行はしない。監視端末の停止中は検知が遅れる。

- 毎月2日午前10時以降の最初の確認では、正常な場合も月1回、対象月・結果・確認時刻を通知する。当日中に通知が届かなければ、監視端末の稼働、実行予定、gh の認証、通知先を確認する。その後は異常時のみ通知する。
- 更新の再開から最初の定期成功まで、または手動で復旧した後は、定期実行が成功するまで missing や failed が続くことがある。手動実行での復旧を次の手順で確認し、想定内の警告と新しい障害を区別する。手動試算は復旧に数えない。
  1. GitHub で対象実行が書き込みありで成功したこと、開始・終了時刻と取得開始日を確認する。
  2. 次の読み取り専用SQLで現職全員の成功記録を確認する。未記録が0人で、全員が success、確認時刻（日本時間）が対象の実行中、取得開始日がログと一致していれば復旧済み。会議の日付だけでは判断しない。次の定期実行で ok になることも確認する。

```sql
select s.status, s.from_date, count(*) as members,
       count(*) filter (where s.checked_at is null) as missing,
       min(s.checked_at at time zone 'Asia/Tokyo') as first_jst,
       max(s.checked_at at time zone 'Asia/Tokyo') as last_jst
from public.active_legislators a
left join public.kokkai_legislator_import_status s on s.legislator_id = a.id
group by s.status, s.from_date;
```

## 3. Backend API

Render service name: `Ushigaa`

FastAPI の起動コマンド:

```bash
uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT
```

本番環境変数:

```bash
SUPABASE_URL=...
SUPABASE_ANON_KEY=...
ALLOWED_ORIGINS=https://ushigaa.com,https://www.ushigaa.com
CONTACT_RECIPIENT_EMAIL=y.egawa.ahstu0415@gmail.com
SENDGRID_API_KEY=...
SENDGRID_FROM_EMAIL=...
SENDGRID_FROM_NAME=ウシガー
```

デプロイ後の確認:

```bash
curl https://<api-domain>/v1/health
curl https://<api-domain>/v1/legislators?limit=1
```

## 4. Frontend

Cloudflare Pages project name: `ushigaa`

フロントエンドは静的SPAです。Cloudflare Pagesでは以下を設定する。

```text
Build command: npm run build
Build output directory: dist
```

本番公開時は `frontend/config.js` の API URL を本番APIへ差し替える。

```js
window.USHIGA_API_BASE = "https://api.ushigaa.com/v1";
```

公開後の確認:

- トップページが表示される
- 議員検索が本番APIのデータを返す
- 議員詳細ページに遷移できる
- 問い合わせフォーム送信後に完了文言が表示される

## 5. SendGrid

1. SendGrid で送信元メールアドレスまたはドメインを認証する。
2. API Key を発行する。
3. Backend の環境変数 `SENDGRID_API_KEY` と `SENDGRID_FROM_EMAIL` に設定する。
4. 問い合わせフォームからテスト送信し、`CONTACT_RECIPIENT_EMAIL` に届くことを確認する。

## 6. 独自ドメイン

1. フロントエンド用ドメインを設定する。
2. API 用のサブドメインを設定する。
   - `api.ushigaa.com`
3. HTTPS が有効になっていることを確認する。
4. フロントエンドの `config.js` が HTTPS の API URL を参照していることを確認する。

## 7. 公開前チェック

- `python -m pytest`
- `node --check frontend/src/app.js`
- API `/v1/health` が成功する
- API `/v1/legislators?limit=1` が成功する
- トップページ、検索結果、議員詳細、About、問い合わせ、利用規約、プライバシーポリシーを確認する
- 問い合わせフォームの送信テストを行う
- スマホ幅で表示崩れがないか確認する
- 未取得データが「衆議院や参議院、政党HPに記載なし」等の方針に沿って表示されることを確認する
