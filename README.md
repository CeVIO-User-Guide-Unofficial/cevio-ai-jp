# CeVIO AI 日本語ガイドの非公式アーカイブ

[オフライン目次](docs/index.md) · [公式ガイド](https://cevio.jp/guide/cevio_ai/)

## 更新方法

Python 3.10 以上でリポジトリのルートから実行します。

```sh
python -m pip install -r requirements.txt
python cevio_spider.py
python -m unittest -v
```

通常は HTML を再確認し、サーバーが対応していれば条件付き GET を使用します。
画像は SHA-256 が一致するローカルファイルを再利用します。
同じ URL の画像の差し替えも確認するには `--refresh-images` を付けます。
`--offline` は保存済み HTML と画像だけで再生成と検証を行います。
別の保存先は `--output DIR`、並列数は `--workers 1` から `--workers 8` で指定できます。

## 保存内容

- `docs/index.md` は全ページへのリンク集です。既存の 39 パスは `legacy_paths.json` で維持し、新規パスは URL から生成します。
- `docs/raw/` は元の HTML です。オフライン閲覧には Markdown を使用してください。
- `docs/images/` はガイドの画像です。インストーラーや外部サイトはリンクのままです。
- `docs/manifest.json` は URL、保存先、ハッシュと HTTP 検証情報を記録します。
- `docs/errors.json` に取得・変換・検証の失敗があれば終了コードは非ゼロです。検証に成功してから個々のファイルを置き換えます。リンクが消えた旧ファイルは自動削除しません。

公式サイトのナビゲーションと本文からたどれるページが対象です。過去のお知らせの相対リンクと余分な引用符は変換時のみ補正します。
