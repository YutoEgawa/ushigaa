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

国会質疑データの週次差分更新は GitHub Actions の `Weekly Kokkai Import` で実行する。GitHub Repository Secrets に以下を設定する。

```text
SUPABASE_URL=...
SUPABASE_SECRET_KEY=...
```

`SUPABASE_SECRET_KEY` は GitHub Actions のサーバー側ジョブだけで使い、フロントエンドや公開APIには置かない。Supabase の legacy service_role key を使う場合は、代わりに `SUPABASE_SERVICE_ROLE_KEY` という Secret 名でも動作する。定期実行では、実行日と前回成功日の早い方（日本時間）から180日前までさかのぼる。公開が遅れた会議録や途中失敗分が次回の対象から外れないよう、DB上の最新会議日は起点に使わない。前回成功から14日を超えて空いた場合は前回の取得開始日も含める。成功記録がないときは2023年1月1日から取得する。180日を超えて公開される会議録は別途、開始日を早めて照合する。

- 週次更新は月曜午前3時（日本時間）。公式APIで会議を10件ずつ取得し、次の取得まで最低5秒空ける。対象は現職の議員と院・氏名が一致し、肩書が付かない発言。元職の過去分は削除しない。
- 手動実行は既定で試算のみ。開始日を指定し、対象期間・会議数・発言数・質疑グループ数を確認する。表示件数には登録済みの分も含む。人数制限や180日未満の指定は試算だけに使う。本番書き込みは別途承認を得た後、全員を対象に同じ範囲で行う。旧 next モードは廃止した。
- 会議、発言、質疑グループの順に保存し、すべて保存できた場合だけ成功を記録する。途中で失敗した場合、一部のデータが残ることがある。ログの最後の stage と batch、例外の種類を確認し、原因の解消後に同じ開始日で再試算する。再取り込みでは同じ会議・発言番号の重複を防ぐ。削除はしない。
- 公式側の件数変動、同じ院での氏名重複、記録済みの期間に対する想定外の0件は保存前に停止する。接続障害とサーバー側のエラーは最大4回まで試し、アクセス制限時は再試行しない。実行ログには鍵・接続先・応答本文を残さない。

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
