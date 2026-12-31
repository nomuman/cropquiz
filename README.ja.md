# cropquiz

家族写真は、少し隠すだけでクイズになる。

自分の写真から、単一HTMLの「少しずつ見えるクイズ」を作る。
タイル・ぼかし・ズームで隠して、早く当てるほど高得点。
ファイルを送るだけ。サーバーなし、アップロードなし、アカウントなし。

```bash
pip install git+https://github.com/nomuman/cropquiz

cropquiz demo                       # 写真なしで3問
cropquiz build dog.jpg --answer "犬" --hint "公園で待ってる"
cropquiz build --manifest examples/quiz.json --out family.html
```

## 送っても安全な理由

写真には撮影場所が入っている。「どこでしょう？」の答えが
ファイルの中に書いてあったら台無し。

埋め込む前に、JPEGのEXIF/XMP、PNGのテキスト、WebPのEXIF/XMPを消す。
事前確認は `cropquiz inspect dog.jpg`。

生成ページは通信しない。答えはハッシュと符号化した形で入るので、
ソースにそのままは見えない。ただし秘密ではない。解こうと思えば解ける。

## モード

- `tiles` タイル24枚がランダム順に開く
- `blur` 強いぼかしが少しずつ晴れる
- `zoom` 一部を拡大した状態から引いていく（`--focus 40,60`）
- `mixed` 3つを順番に（既定）

`--choices "猫,鳥,犬"` で選択肢ボタン、`--aliases "いぬ,dog"` で別表記OK。
大きい写真は `--width 1200`（Pillowがあるときだけ縮小）。
必須の依存なし。

MIT。[English](README.md)
