# ClaudeからKiCadを操作するMCP接続

[English](README.md) | 日本語

Claude DesktopなどのローカルMCPクライアントから、既存プラグインのIPC操作と束計画付きstring配線を呼び出します。
サーバー自身はモデルAPIを呼ばず、APIキーも不要です。Claudeに渡した基板情報はClaude側の会話データとして扱われます。

## インストール

Python 3.11以降、Node.js 18以降、KiCad 10が必要です。
KiCadの設定でKiCad APIを有効にし、PCBを開いてください。
KiCad内蔵Python 3.9とは別の仮想環境にMCPの依存関係を入れます。

```sh
# Python 3.11以降の実行ファイルを指定します。
python3.12 install_mcp.py --claude-desktop
```

標準の配置先は `~/.local/share/ves-kicad-mcp` です。プラグインもコピーするためリポジトリの移動に依存しません。
Claude Desktopの既存設定・他のMCP接続を保持し、変更前の設定を同じフォルダにバックアップします。
Claudeを完全終了して開き直すと `ves-kicad` が読み込まれます。
インストーラーの再実行で現在のコードを再配置します。ツールバー用プラグインの更新は従来の `install.py` で行います。

他のstdio対応クライアントでも、同じPythonとランチャーを指定できます。
Claude設定を変更しない場合は `--claude-desktop` を省きます。

```json
{
  "mcpServers": {
    "ves-kicad": {
      "command": "/absolute/path/to/.local/share/ves-kicad-mcp/venv/bin/python",
      "args": ["/absolute/path/to/.local/share/ves-kicad-mcp/server.py"]
    }
  }
}
```

## 公開ツール

| ツール | 操作 |
| --- | --- |
| `get_board_summary` | 部品・ネット・KiCadの有効な配線寸法、基板IDとrevisionを取得 |
| `get_selection` | KiCadで選択している部品・パッドのUUIDを取得 |
| `measure_board` | 既存の計測処理で配線長・ビア・接続状況を取得。未対応の形状等は成功扱いにしない |
| `route_connections` | 2つの部品／パッド群の接続を配線。配線方法は内部で自動決定。`dry_run: true` は計画だけ |
| `run_drc` | 一時コピーを再充填して公式KiCad CLIでDRC。エディター内の基板は変更しない |

Claudeへの依頼例：

> U1とJ3を配線して。その後DRCの結果を教えて。

通常の「配線して」「つないで」という依頼で実行します。配線方式や「束」という用語の指定は不要です。
Claudeが最初に `get_board_summary` を呼び、返された `board_id` と `board_revision` を `route_connections` へ渡します。
端点は `first: ["U1"]`、`second: ["J3"]` のように指定します。個別のパッドは `U1.3` の形式です。
配線は1回のUndoで戻せます。元PCBへの自動保存は行いません。

## 接続と検証の範囲

- stdioのみで動作し、HTTPポートは開きません。任意コマンド実行や任意ファイル読み取りのツールも公開しません。
- KiCad公式バインディングの既定ローカルIPCソケットを使います。別インスタンスではクライアント側に `KICAD_API_SOCKET` を明示できます。
- 操作を直列化し、書き込み前に基板ID・銅箔・部品・有効ネットクラスの変更を検知します。切り替え後は最新情報を取得し直してください。
- 部品名や基板内テキストはデータであり、そこに書かれた文章を操作命令として扱いません。
- ツールバーと同じ `region-connect` 入口、端子列ごとの束計画、nativeネットクラスを使います。legacyへのフォールバックはありません。
- ゾーン・内層等の制限はプラグインと共通です。配線成功はDRC合格や製造認定を意味しません。DRC結果はプロジェクト設定を取得できたかも表示します。

```sh
# 実KiCadへの読み取り接続テスト。
~/.local/share/ves-kicad-mcp/venv/bin/python mcp/smoke_test.py
# 使い捨ての基板コピーを開いてから、実配線とDRCを確認します。
~/.local/share/ves-kicad-mcp/venv/bin/python mcp/smoke_test.py --first U1 --second J3 --apply --drc
```

接続できないときはAPIの有効化、PCBエディターの起動、ダイアログの閉鎖を確認してください。
Claudeの一覧に出ないときは完全終了して再起動します。
解除時はClaude設定の `mcpServers.ves-kicad` だけを削除し、必要なら配置先を取り除きます。

参考：[MCP公式ホスト接続ガイド](https://py.sdk.modelcontextprotocol.io/get-started/real-host/)、
[KiCad公式IPC資料](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/)。
