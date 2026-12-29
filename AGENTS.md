# ushigaa.com の開発

## 作業の進め方
- 開始時に現在のブランチと `git status --short` を確認する。Orca で並行作業する場合は担当のワークツリーで作業し、他の作業内容を保持する。
- 既存ファイルの変更、削除、sudo の実行、git push の前には、対象と操作を説明してユーザーの確認を得る。依頼なしでのコミットや公開は行わない。
- .env の内容や認証情報を画面、ログ、回答に表示しない。.env を自動コピーせず、ステージやコミットの対象にしない。
- レビューを依頼された場合は編集せず、該当箇所、影響、確認方法を報告する。別のワークツリーの未コミット変更は自動では見えないため、レビュー対象のパスまたは差分を確認する。

## 起動と検証
- フロントは frontend/ 配下。リポジトリ直下で `python3 -m http.server 5173 --bind 127.0.0.1 --directory frontend` を実行する。同時起動時は別のポートを使う。
- フロントのビルドは Node.js 20 以上で `npm run build`。既存の dist/ を削除して作り直すため、存在する場合は実行前に確認する。現在は JS の外部依存もロックファイルもない。
- frontend/config.js の接続先に注意する。ローカルで画面を開いても、本番 API に接続することがある。実データの変更や実送信は行わない。
- API は backend/app/ の FastAPI。Python 3.11 以上でワークツリーごとに .venv を用意する。初回は `python3 -m venv .venv`、続けて `.venv/bin/python -m pip install -e '.[dev]'` を実行する。Orca のセットアップが完了していれば不要。
- API の起動には SUPABASE_URL と SUPABASE_ANON_KEY が必要。開発用の設定を用意した場合のみ `.venv/bin/python -m uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000` で起動する。ヘルスチェックは /v1/health。
- テストは `.venv/bin/python -B -m pytest -q -p no:cacheprovider`。画面変更時は狭い画面と広い画面で主要な操作を検証し、実際に確認した結果と未確認の項目を区別する。
