# A股每日复盘自动化

这个仓库用于承载 Codex 自动化任务「每日A股行情飞书简报」。

它是独立项目，不承载「数据搜集和回测」项目代码，也不再绑定
`ashare-data-warehouse` 仓库。Codex Cloud 环境应绑定这个仓库，避免云端任务
被归类到回测项目中。

用途：

- 每个交易日中国大陆时间晚上 8 点运行。
- 使用 Tushare、外部新闻、产业数据和宏观数据综合分析 A股。
- 重点关注半导体、光通信和其它 AI 相关产业链。
- 通过飞书机器人推送每日复盘和下一个交易日/节后展望。

说明：

- 不要在这里存放 Tushare token、飞书 webhook 或其它密钥。
- 密钥应配置在 Codex 自动化运行环境变量中。
- 本地兜底密钥文件如 `.secrets/feishu.env` 只允许存在于本机，已被 `.gitignore` 排除。

常用命令：

```bash
python3 -m pip install -r requirements.txt
python3 scripts/a_share_brief_tools.py collect
python3 scripts/a_share_brief_tools.py send outputs/a_share_brief_YYYYMMDD.md
```
