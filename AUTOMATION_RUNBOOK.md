# 每日A股行情飞书简报自动化运行手册

## 数据 fallback

当 Tushare 接口返回无权限、积分不足、频率超限或空结果无法解释时，本自动化不能直接跳过结论。处理顺序：

1. 保留 Tushare 已成功返回的数据，并在简报中说明失败接口和影响范围。
2. 先区分 SDK 空表与真实接口无数据。云端 dry run 已验证：`api.tushare.pro` direct POST 可正常返回数据，但 `tushare` SDK 曾对同一 token 返回空表；遇到这种情况，优先改用 direct POST，并只输出 code/msg/行数，不输出 token。
3. 若 direct API 也无权限、积分不足、频率超限或缺失，则联网检索替代数据，优先级为官方/交易所/公司公告/行业协会，其次权威财经媒体，再次券商或产业调研线索。
4. 标注替代口径，不把网页线索写成 Tushare 精确字段。
5. 对缺失部分使用代表股篮子、ETF/指数、交易所公告、公司财报公告、行业协会数据或宏观官方数据补证据。

重点替代源：

- 公告/业绩/风险提示：上交所、深交所、北交所、巨潮资讯网、上市公司投资者关系页面。
- 行业/概念/板块资金：交易所行情、指数公司、东方财富/同花顺/申万口径、相关 ETF 和代表股篮子。
- 涨跌停/连板/情绪：交易所行情、东方财富涨跌停池、同花顺涨停复盘、权威财经媒体复盘。
- 宏观/跨市场：国家统计局、中国人民银行、国家外汇管理局、财政部、海关总署、中国外汇交易中心、中债、Fed/BLS/BEA/ISM。
- AI产业链：SIA/WSTS/SEMI、英伟达、AMD、Broadcom、Marvell、Micron、ASML、应用材料等财报公告，以及工信部/交易所/公司公告。

## 当前自动化运行条件

本地自动化定义位于 `/Users/chenziheng/.codex/automations/a/automation.toml`，目标关键配置：

- `kind = "cron"`
- `status = "ACTIVE"`
- `execution_environment = "worktree"`
- `cwds = ["/Users/chenziheng/Documents/量化分析代码/A股每日复盘自动化"]`
- 运行时间：Asia/Shanghai 工作日 20:00。

这表示当前配置依赖本机 Codex app 和本机工作区。根据 Codex 手册，项目级自动化运行时，本机必须开机、Codex 必须运行、项目路径必须可用。Mac 睡眠不是可靠运行状态。

网页核验补充：

- 旧 Codex Cloud 环境已重命名为 `旧环境-数据仓库-勿用`，仍绑定仓库 `Teamo625/ashare-data-warehouse`，因此从旧环境发起的云端任务会被归类到本机「数据搜集和回测」项目。
- 当前应使用的 Codex Cloud 环境为 `A股每日复盘飞书推送`，绑定仓库 `Teamo625/ashare-daily-brief-automation`，环境 ID 为 `6a34f3d64cc081919bec7aa802142fa7`。
- 新环境镜像为 `universal`，工作目录为 `/workspace/ashare-daily-brief-automation`。
- 新环境变量包含 `TUSHARE_TOKEN`、`FEISHU_WEBHOOK_URL`、`FEISHU_WEBHOOK_KEYWORD`。不要在文档、日志或提交中写出变量值。
- 新环境已开启代理网络访问，HTTP 方法为所有方法，允许域名覆盖 Tushare、飞书、清华 PyPI、主要宏观官方源、交易所/公告源和 AI 产业链来源。
- 已存在的历史任务卡片保留创建时的环境名称快照，不会因为环境重命名或换仓库自动迁移到新项目。

旧环境云端 dry run 结果：

- Python、`tushare`、`pandas` 可用。
- 飞书 webhook 测试消息发送成功。
- `api.tushare.pro` 可达，direct POST 调用 `trade_cal` 和 `daily` 成功返回数据。
- `tushare` SDK 在云端对同类调用返回过空表，因此正式自动化应保留 direct POST fallback。
- 宏观/产业官网如国家统计局、央行、SIA、SEMI 在当前 allowlist 下被代理返回 403，说明联网检索能力还不完整。

## 若要改成 Mac 睡眠也能独立完成

若要完全依赖 Codex Cloud 而不是本机 project/worktree 自动化，云端环境至少需要：

1. 代码/脚本在 Git 仓库中，云端能 checkout。
2. 云端环境安装 Python 与 `tushare`。
3. 在云端环境变量中配置 `TUSHARE_TOKEN`、`FEISHU_WEBHOOK_URL` 或 `LARK_WEBHOOK_URL`、`FEISHU_WEBHOOK_KEYWORD`。不要依赖本机 `.secrets/feishu.env`。
4. 开启 agent internet access，并允许检索所需域名或开放必要 GET/HEAD 请求；否则联网新闻/宏观检索无法在 agent 阶段完成。当前新环境已额外允许 `api.tushare.pro`、`open.feishu.cn`、`pypi.tuna.tsinghua.edu.cn` 以及主要宏观/产业检索域名。
5. 飞书 webhook 需要允许云端出口访问；推送是 POST，请不要只开放 GET/HEAD。
6. 跑一次云端 dry run：只验证 Tushare、联网检索和飞书测试推送，不输出密钥。

Computer Use 的“locked use”只能处理 Mac 锁屏后的短时 UI 操作，不等同于 Mac 睡眠下的独立后台自动化。
