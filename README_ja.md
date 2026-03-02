# launchd-mcp

macOS の `launchd` ジョブを MCP ツールとして管理するプロジェクトです。

このリポジトリには以下が含まれます。
- `launchctl` をラップする MCP サーバー（`main.py`）
- Python スクリプトタスク（`link.igtm.launchd-mcp.*`）の作成・一覧・削除・ログ取得
- MCP 実装なしで生の CLI 運用をするための Agent Skill（`skills/launchctl/SKILL.md`）

## 主な機能

- 基本 `launchctl` 操作:
  - `list`, `print`, `kickstart`, `bootstrap`, `bootout`, `enable`, `disable`
- 管理タスク操作:
  - `create_or_update_python_task`
  - `list_python_tasks`
  - `get_python_task_logs`
  - `remove_python_task`
- スケジュール/イベント:
  - `StartInterval`（秒単位）
  - `StartCalendarInterval`
  - `WatchPaths`
  - `QueueDirectories`
- 実行チューニング:
  - `KeepAlive`, `ThrottleInterval`, `ProcessType`, `Nice`, `Umask`, `HardResourceLimits`

## 要件

- macOS (Darwin)
- Python 3.13+
- `uv`

## インストール

```bash
git clone git@github.com:igtm/launchd-mcp.git
cd launchd-mcp
uv sync
```

## MCP サーバー起動

```bash
uv run main.py
```

## Claude Desktop 設定例

`~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "launchd": {
      "command": "uv",
      "args": [
        "--directory",
        "/ABSOLUTE/PATH/TO/launchd-mcp",
        "run",
        "main.py"
      ]
    }
  }
}
```

## ログ保存先

- `~/.local/share/launchd-mcp/logs/{label}.out.log`
- `~/.local/share/launchd-mcp/logs/{label}.err.log`

## テスト

```bash
uv run pytest
```

## Agent Skill を使いたい場合

MCP 実装は使わず、`launchctl` / plist / shell で同仕様を運用したい場合は以下を参照してください。

- `skills/launchctl/SKILL.md`

この Skill は本リポジトリと同じラベル規約・パス規約で管理できるように作ってあります。

## 注意

- stdio MCP サーバーでは、プロトコル以外の `stdout` 出力をしないでください。
- `python_script` は未検証入力として扱い、必要に応じて検証してください。
- `launchctl bootstrap` 前に `plutil -lint` で plist を検証してください。
