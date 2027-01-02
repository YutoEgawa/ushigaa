# 議事録の本文を一度だけ保存する段階別移行

**本番は変更前。資料と試験の段階。** 閲覧APIの順序修正（PR #14）は先行済み。質疑IDと発言IDの順序を残し、発言本文を表示時に改行2個でつなぐ。旧一括方式の4本は使用禁止。[比較試験](kokkai-comparison-trial.md)は検討時の記録で、以下の現行手順を使う。

## 実行条件

- 承認は[AGENTS.md](../AGENTS.md)に定める方法で得る。本番への書き込みと削除は、準備、各回の区間照合、切り替え、取り消し、旧表削除の操作ごとに別々に承認を得る。旧表削除の承認は観察後に得る。控えの取得は本人が行い、AIにパスワードを渡さない。
- 各段階の前にGitHub Actionsで対象のワークフローが無効で、実行中・待機中の処理もないことを確認する。**Monthly Kokkai Importを有効にしない。手動実行もしない。** 準備から旧表削除まで、観察期間を含めて控えの取得、会議録の更新、議員の行の削除が止まる。議員データの変更、関連する表・権限・関数・トリガーの変更や保守作業も行わない。Member reviewの調査は続けてよいが、反映は旧表削除後の控えと復元確認が済むまで待つ。閲覧の計画停止は設けないが、切り替えや取り消し時に短い待ちがあり得る。
- 実行担当は対象プロジェクト、現在の段階、レビュー済みの原本のSHA-256を照合する。承認されたSQLを、開始から確定まで1ファイルずつ1回の `execute_sql` にまとめる。下記の区間指定と削除許可だけは送信時にメモリ上で置き換える。原本の編集、分割、自動再送は禁止。
- ロック待ち上限は各2秒。文ごとの制限は準備45秒、照合5秒、その他10秒。連携側の上限や待ち時間は別。12月30日の本番読み取り測定は管理表用の15,525件が2.287秒、先頭バイト00の61件が0.426秒、08〜0fの493件が2.718秒、質疑最多議員の最新50件が0.137秒。実行計画の計測値であり、データの一致や本番の書き込み時間を示すものではない。準備は読み取り実測の3倍以上、上限60秒の範囲で設定した。

| 原本 | SHA-256 |
| --- | --- |
| `data/prepare_kokkai_groups.sql` | `705ec10f4011d306bcc77084a0ab09fd60cdd2b2e0c6fd8f57235f293468ea3e` |
| `data/verify_kokkai_groups.sql` | `bba2756299f109fa5e56d09bab65a21bfeb95d95e353572cad5d8c56b8a4b50b` |
| `data/switch_kokkai_groups.sql` | `d82bf3e132510f00677899f463ff72d397f56d9bb30a15110f697d00b788db5f` |
| `data/cancel_kokkai_groups.sql` | `215f3f59535a298be028e2f8a47e94a34636ceeb8975275a260086ea4f63592c` |
| `data/revert_kokkai_groups.sql` | `6c041af8a2a45f8391cd327c96679287dac5d9ab639e2cfc5ee7d6ef35151c2c` |
| `data/finalize_kokkai_groups.sql` | `30149be2b284a4cb065dd61c22c784d5af1e52061785827176c565c3bd116755` |

## 状態と判定

種類 r は表、v はビュー。初回取り込みまでどの段階でも会議3,472、発言140,915、質疑15,525、議員712を維持する。鬼木誠議員は衆院29質疑231発言、参院59質疑508発言。数や状態が違えば止める。

| 状態 | 公開の種類 | 退避した旧表 | 新表 | 画面と次の操作 |
| --- | --- | --- | --- | --- |
| 変更前 | r | なし | なし | 従来の画面。控えの復元確認後に準備 |
| 準備済み | r | なし | あり・非公開 | 従来の画面。照合を進め、完了後に切り替え。中止時は cancel |
| 切り替え済み | v | あり | あり・読取可 | 同じ内容を新方式で表示。数日観察し、問題時は revert。確認後のみ旧表削除 |
| 削除後 | v | なし | あり・読取可 | 新方式の表示。新しい控えと復元確認後に公開手続き。直接の取り消し不可 |

```sql
select pg_database_size(current_database()) as db_bytes,
       to_regclass('kokkai_frozen.kokkai_question_groups') is not null as old_table,
       to_regclass('public.kokkai_question_group_meta') is not null as new_table,
       (select relkind from pg_class where oid='public.kokkai_question_groups'::regclass) as kind,
       (select count(*) from public.kokkai_meetings) as meetings,
       (select count(*) from public.kokkai_speeches) as speeches,
       (select count(*) from public.kokkai_question_groups) as groups_total,
       (select count(*) from public.legislators) as members;
select l.house, count(g.id) as questions, sum(g.speech_count) as grouped_speeches,
       (select count(*) from public.kokkai_speeches s where s.legislator_id=l.id) as speeches
from public.legislators l left join public.kokkai_question_groups g on g.legislator_id=l.id
where translate(l.name_kanji,' 　','')='鬼木誠' group by l.id,l.house;
```

## 1. 準備と全件照合

1. 準備前に「中断と応答不明」のロック確認を1回実行し、通常時の `running` が0であることを確かめる。0以外なら開始しない。変更前の件数、権限と下記の匿名閲覧結果を記録する。開始条件は対象DBが400,000,000バイト未満。管理画面で契約上限と一時領域を含めた空きも確認する。鬼木議員の修正後の[控えと復元確認](db-backup.md)が必要。12月30日19時44分の控えは修正前。準備済みから旧表削除までは控えを取得できない。
2. `prepare` を実行する。新しい管理表と非公開ビューを作り、会議・発言・旧質疑・新表の追加、変更、削除、全消去を止める。連動削除も止める。準備が失敗したら状態を確認し、自動で先に進まない。公開表示は変更前のまま。一般利用者、ログイン利用者、取り込み用の役割に新表と準備用ビューの読み取り権限がないことを確かめる。
3. `verify` は質疑ID先頭1バイトの0〜255を使う。原本中の `verify_range(0,1)` 1か所だけを、対象の開始番号と連続区間数（1〜4）の整数にする。標準は区間0だけ、次に区間1〜3、その後は4〜7から252〜255まで4区間ずつ63回の合計65回。並行実行しない。1回でも3.5秒を超えたら、次の未完了区間から2区間ずつに減らす。残り1区間なら1区間だけにする。5秒の時間切れ時は停止し、下記の方法で状態を確認する。
4. 両側を同じID範囲で絞り、欠落と余分な行を含め全列を比較する。差があればその回の記録は一切確定しない。**差異時は自動続行しない。** 番号を記録して原因を調査し、必要なら取り消す。照合結果は同じ準備期間内だけ有効。4表の識別子・物理ファイル番号、変更を止める処理の識別子・版・有効状態などを確認する。一時的な解除や作り直しを検出したら停止する。
5. 下記の結果が256区間、15,525件、未完了なしとなり、新旧両方の総数とも一致した場合だけ切り替え可能。照合は一巡だけ。以後は変更禁止を維持して記録を使う。

```sql
select count(*) as completed, sum(verified) as verified from kokkai_frozen.progress;
select i as pending from generate_series(0,255) i
where not exists (select from kokkai_frozen.progress p where p.bucket=i) order by i;
```

### 中断と応答不明

**会議録の取り込み（手動・月次共通）**

- 読み取りは一時的な障害時に最大4回試す。会議保存と更新記録は各1回だけ送る。エラーや応答不明なら会議IDまたは「更新記録」を表示して異常終了する。会議で止まれば次の会議や更新記録には進まない。更新記録で止まれば全会議の応答は受領済み。いずれも失敗を記す追加の送信はしない。発言者の判定保留による error は全会議の処理後に記録する別の状態。
- 取り込みは running を書かない。ジョブの終了を確認し、別接続で時間制限付きの次の読み取りを数秒空けて2回行う。待機中のロックも数える。DBの自動整理でも0以外になることがあるため、時間を空けて再確認する。0以外や状態不明なら再開せず、処理元と終了状況を調べて報告する。接続終了でロックは解放される。強制終了や残存する古い running 記録の修正は自動で行わず、対象と根拠を確認して別承認を得る。

```sql
select count(distinct pid) as running from pg_locks
where database = (select oid from pg_database where datname = current_database())
  and pid <> pg_backend_pid() and mode <> 'AccessShareLock'
  and relation in ('public.kokkai_meetings'::regclass, 'public.kokkai_speeches'::regclass,
                   'public.kokkai_question_group_meta'::regclass,
                   'public.kokkai_legislator_import_status'::regclass);
```

停止した会議を含め、会議ID・発言IDと本文・質疑の発言順・更新記録の日時と件数を送信予定分と照合する。応答がなくても保存済みの可能性がある。同一内容なら保存済みの会議は変わらないが、再取得時の公式記録や議員一覧、更新記録の時刻は変わり得る。差分と原因を確認し、再実行は別承認を得る。再実行時は必ず初回と同じ開始日を明示する。今回の取り込みは初回も再実行も `--from-date 2026-01-01` を必ず指定する。

**表の切り替え作業**

エラー時は止めて本人に報告する。特に `current transaction is aborted` なら `ROLLBACK;` だけを送り、元の接続が終了したか別途確認する。別接続の取り消しでは元の処理を取り消せない。**無応答を失敗とみなさない。** 接続が切れても処理が確定することがある。旧表削除のレビュー試験でも確認された。次の読み取りを別接続で数秒空けて2回行い、両方とも `running` が0なら対象の処理は動いていないとみなす。その後、状態の表と照合の記録で結果を判定する。ロックの有無だけで成功・失敗を決めない。0以外、確認エラー、状態不明なら先に進まない。

```sql
select count(distinct l.pid) as running
from pg_locks l
where l.database = (select oid from pg_database where datname = current_database())
  and l.pid <> pg_backend_pid()
  and l.relation in ('public.kokkai_meetings'::regclass, 'public.kokkai_speeches'::regclass, 'public.kokkai_question_groups'::regclass)
  and l.mode in ('ShareLock','ShareRowExclusiveLock','ExclusiveLock','AccessExclusiveLock');
```

対象区間の記録がすべてあれば完了。すべてなく、原因が通信断や時間切れで、処理の終了を確認できた場合のみ、本人の承認範囲を確認して同じ未完了区間だけを再開できる。一部だけある、差異が出た、保護が変わった場合は再送しない。

## 2. 切り替えと数日間の観察

切り替えの承認時に、ロック待ちで失敗した場合に限りもう一度だけ実行してよいかを本人が決める。明示的な許可があり、失敗理由がロック待ちで、処理の終了と準備済みの状態・照合記録が変わっていないことを確認した場合のみ、手動で1回に限って再実行できる。無応答や他のエラーには適用しない。

`switch` は変更禁止と完了記録を確認し、公開の一覧、集計、旧表の順にロックして名称・ビュー・読み取り権限を切り替える。旧表は非公開で保持する。変更前と切り替え直後、その後数日間、同じ匿名APIで以下を比較する。DBでの確認は読み取り専用で匿名の役割を使用し、集計の結果を同じ並びで照合する。

- 一覧の総件数と分野別集計。全議員の質疑数は0件も含めて比較する。
- 質疑最多の議員の先頭50件・最終ページ・詳細・ランキングを確認する。日付降順、会議名と質疑ID昇順で、件数・順序・本文を見比べる。
- 同じ条件で所要時間と失敗の有無を記録する。最新50件が1秒を超える、エラーが続く、表示や権限に差がある場合は削除を見送り、原因を調べる。

```sql
begin read only;
set local role anon;
select count(*) from public.kokkai_question_group_rows;
select * from public.kokkai_question_topic_counts order by legislator_id,meeting_topic;
select l.id,count(g.id) as questions from public.legislators l
left join public.kokkai_question_group_rows g on g.legislator_id=l.id
group by l.id order by questions desc,l.id;
commit;
```

取り消す場合は本人の承認後、切り替え前は `cancel`、切り替え後は `revert` のみを使う。差異や照合未完了があっても本文の再照合をせず戻す。元の表・権限・ビュー・件数と変更禁止の解除を確認する。手動で元の表自体が変更されていた場合、その内容までは直らないため記録と控えを確かめる。

## 3. 旧表を削除する場合

- 本人に、修正後の控えの復元確認日時、256区間すべての照合結果、現在の表と件数、数日間の画面・応答時間・権限の確認結果、空き容量を示す。更新停止が継続していることを確認する。以下の見込みが450,000,000未満かつ現在も450,000,000未満で、契約上の余裕もあること。
```sql
select pg_database_size(current_database()) as current_bytes,
       pg_database_size(current_database()) -
       pg_total_relation_size('kokkai_frozen.kokkai_question_groups') + 120000000 as budget_bytes;
```
- **旧表削除は別承認。確定後は元の表へ直接戻せない。** `finalize` の原本を確認し、送信時だけ `'not-approved'` の1か所を `'approved'` に置き換える。送信文のSHA-256は `c4ccf6e0fc6af71be44bb6212c617edca6ea8ec6c12a13c94b93acc14744f3ae`。削除前に保護と完了件数を再確認する。表の削除時は議員・会議の表にも短いロックがかかる。重い処理は後続の別接続で行う。
- 削除後の状態と匿名閲覧を再確認し、本人が直ちに新しい控えを取得して復元を確認する。問題時は更新を停止したまま、別環境の控えと照合して復旧を相談する。
- **mainへの取り込みは旧表削除後の控えと復元確認の後**。新しい保存先が使えるまで旧版を維持し、取り消しに備える。事前に内容をレビューし、公開の一括承認と自動チェックの成功を確認する。**旧表削除から新しい保存プログラムがmainに入るまで、旧版の取り込みを動かさない。** 旧版は発言を保存した後、読み取り専用になった質疑の表に書き込めず、発言だけが増えて質疑がない状態になる。Monthly Kokkai Importを有効にしない。手動実行もしない。初期作成SQLも再実行しない。

## 4. 初回取り込みと再開

- 別承認後、2026年1月1日から取り込み予定日までを試算する。以前の調査では差分のある743会議（未登録665会議、登録済みで発言不足78会議）と追加候補45,893発言が目安。取得総数と差分を区別し、下記の125質疑の補完も確認する。試算で件数、対象日、同姓同名の保留、容量を確認し、問題がなければ同じ期間を新しい方法で取り込む。閲覧停止は予定していない。取り込み中は完了済みの会議から表示が変わる。全期間の所要時間は未測定。
- 会議・発言・質疑を1会議ずつまとめて保存する。失敗した会議は途中の状態で残らない。先に完了した会議は残る。全会議の保存後に更新記録を書く。通信断では完了状況が不明な場合がある。保存件数・成功記録・保留を照合し、原因解消と承認後に同じ期間を再送する。[付け替えで止まったときの対処](kokkai-speaker-audit.md#失敗通知が届いたとき)を参照する。本人の付け替え警告は自動で回避せず、公式の発言ID、肩書、会派を照合する。
- **初回取り込み開始後は本番での直接の切り戻しを避ける。** 追加分の消失を防ぐため、別環境へ控えを復元し、追加・変更分を照合して復旧案を承認に回す。件数・表示・更新記録・残容量を確認し、問題がなければ月次の自動更新を別承認で再開する。


### 容量の再計算と初回の増加

12月30日に本番で読み取った値。発言表152,231,936＋索引27,820,032＝180,051,968バイト、旧質疑表149,561,344＋索引3,227,648＝152,788,992バイト。以下は対象DB単体の見込みで、作業時に再測定する。

| 時点 | バイト数 | 根拠 |
| --- | ---: | --- |
| 開始前 | 357,365,427 | 実測。400,000,000まで42,634,573 |
| 旧表退避中 | 372,365,427 | 開始前に試験増加分と余裕を含む15,000,000を加算 |
| 旧表削除後 | 219,576,435 | 退避時の見込みから旧表・索引を控除 |
| 削除前に確かめる予算 | 339,576,435 | 削除後の見込みに安全余裕120,000,000を加算 |
| 初回取り込み後 | 281,680,294 | 削除後に62,103,859を加算。新規取得前に再計算する |

7月17日以降の304会議だけでは、年初からの未登録分と登録済み会議の不足分を見落とす。以前の調査件数を前提に、次の各項をバイト単位で切り上げて合算した。全期間を再取得して数え直した値ではない。

- 発言と索引は180,051,968 × 45,893 ÷ 140,915 で58,639,073。
- 新しい質疑表と索引は試験値9,617,408 × 45,893 ÷ 140,915 で3,132,184。
- 会議表と索引は試験値966,656 × 665 ÷ 3,472 で185,146。登録済み78会議を重ねて数えない。
- 既存発言の質疑補完は試験時の増加147,456を加算する。

計画上は約285 MB、増加が大きい場合は320 MBも想定する。いずれも保証上限ではない。発言の長さ、索引の空き、更新行、一時領域によって変わるため、初回試算の実件数と直前の空き容量で再計算する。

初回は新規分以外にも質疑が増える。4月14日〜5月20日の60会議で、保存済みの1,075発言が質疑に未収録だった。試験用の写しで再送すると59会議の1,069発言から**125質疑**を補完し、15,525→15,650件になった。会議数と発言数は不変。2回目の会議変更は0件。5月20日の「両院」1会議の6発言（2組）は対象外のままで、推測で割り当てない。初回はこの補完と新規分を区別し、差があれば発言IDを調べる。

[試験用の手順と結果](kokkai-rehearsal-local.md)は本番では使わない。

## PRに含める15ファイル

使用禁止の旧一括SQL4本は作業フォルダに残し、PRには含めない。AGENTS.mdの改定も別に扱う。

- `backend/tests/test_kokkai_import.py`
- `data/cancel_kokkai_groups.sql`
- `data/create_kokkai_speech_tables.sql`
- `data/finalize_kokkai_groups.sql`
- `data/prepare_kokkai_groups.sql`
- `data/revert_kokkai_groups.sql`
- `data/switch_kokkai_groups.sql`
- `data/verify_kokkai_groups.sql`
- `docs/api.md`
- `docs/kokkai-comparison-trial.md`
- `docs/kokkai-rehearsal-local.md`
- `docs/kokkai-rehearsal.md`
- `scripts/build_kokkai_speech_import_sql.py`
- `scripts/import_kokkai_batch.py`
- `scripts/rehearse_kokkai.py`
