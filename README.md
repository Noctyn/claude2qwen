# claude2qwen

将 Claude 导出的聊天记录（`ZIP` 压缩包或 `conversations.json`）转换为 Qwen Studio（通义千问）兼容的导入格式。

## 功能特性

- **零第三方依赖**：仅使用 Python 3 标准库，开箱即用。
- **完整保留富内容**：支持保留深度思考（`think`）、联网搜索（`web_search`）以及图片/文件附件元数据。
- **自动识别文件与用户 ID**：自动扫描当前目录中的 Claude / Qwen 导出文件，并可自动从现有 Qwen 导出文件中提取 `user_id`。
- **增量合并**：支持将转换后的 Claude 对话直接合并到现有的 Qwen Studio 导出 JSON 中。
- **三种转换模式**：按需在分支树、平铺时间线或独立分支对话之间切换。

## 转换模式 (`--mode`)

| 模式 | 说明 | 适用场景 |
| :--- | :--- | :--- |
| `tree`（默认） | 严格按 `parent_message_uuid` 构建多叉树拓扑，在界面中显示为 `< 1/N >` 版本切换器 | 推荐默认使用，追问时仅携带当前激活分支上下文，最节省 Token |
| `linear` | 将所有提问与回答按时间线平铺为连续的多轮对话，不折叠进版本切换器 | 希望在页面中一次性完整浏览全部历史编辑/重试记录 |
| `split` | 自动查找所有叶子节点分支，将每条独立分支路径拆分为单独对话（如 `标题 (分支 1)`） | 需要把同一对话的不同走向完全拆开保存 |

## 使用方法

```bash
# 默认树形分支模式（自动检测当前目录下的 Claude 导出文件）
python claude2qwen.py

# 平铺连续展示模式
python claude2qwen.py --mode linear

# 分支拆分模式
python claude2qwen.py --mode split

# 指定输入与输出文件
python claude2qwen.py -i conversations-000.zip -o chat-export-claude.json

# 合并到现有的 Qwen Studio 导出文件
python claude2qwen.py --merge chat-export-1788056894538.json -o chat-export-merged.json
```

## 命令行参数

| 参数 | 说明 | 默认值 |
| :--- | :--- | :--- |
| `-i`, `--input` | Claude 导出的 `ZIP` 压缩包或 `conversations.json` 路径 | 自动检测 |
| `-o`, `--output` | 输出的 Qwen Studio 格式 JSON 文件路径 | `chat-export-claude.json`（合并模式自动生成时间戳文件名） |
| `--mode` | 转换模式：`tree` / `linear` / `split` | `tree` |
| `--merge` | 现有的 Qwen Studio 导出 JSON 路径，将转换结果合并进去 | 无 |
| `-u`, `--user-id` | Qwen Studio 用户 ID | 自动从 Qwen 文件提取或生成 UUID |
| `-m`, `--model` | 模型标识符 | `qwen3.8-max` |
| `--model-name` | 模型显示名称 | `Qwen3.8-Max` |

## 导入到 Qwen Studio

打开 Qwen Studio（通义千问网页版/客户端），进入设置中的 **「导入聊天记录」**，选择生成的 JSON 文件即可查看转换后的完整对话与思考过程。

## License

[MIT](LICENSE)
