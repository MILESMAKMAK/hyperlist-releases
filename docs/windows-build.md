# 超级清单 Windows 安装包怎么构建

维护者在本项目现有的发行仓库手动选择私有源码提交。工作流在标准 `windows-latest` 上构建、安装并启动客户端，全部通过后在本仓库创建一份新草稿，附上 Windows x64 安装包和 SHA-256 文件。发布正式版本仍由维护者决定。[工作流](../.github/workflows/windows-draft.yml)

## 本人在 GitHub 网页做三步

| 步骤 | 网页入口 | 选择什么 |
| --- | --- | --- |
| 1．建只读令牌 | [新建 fine-grained personal access token](https://github.com/settings/personal-access-tokens/new) | Resource owner 选 **MILESMAKMAK**，设置有效期，Repository access 选 **Only select repositories → agent-matrix**。在 Repository permissions 只加 **Contents → Read-only**。GitHub 自带 Metadata 只读。生成后由本人保管。 |
| 2．限定可用分支 | [发行仓库的 Environments](https://github.com/MILESMAKMAK/hyperlist-releases/settings/environments) | 新建或打开 **windows-release**。在 **Deployment branches and tags** 选 **Selected branches and tags**，只添加 Branch **main**。确认该仓库的工作流和默认分支只有可信维护者能修改。 |
| 3．填两项环境密钥 | 同一环境的 **Environment secrets → Add secret** | 建 **SOURCE_READ_TOKEN**，填第 1 步生成的令牌。另建 **HYPERLIST_GOOGLE_DESKTOP_CLIENT_JSON**，由本人从原始注册文件填入 Google **Desktop app** 的 JSON。GitHub 不提供读取旧 secret 原值的界面。密钥只填在 GitHub 的 Value 框，至此准备完成。 |

```mermaid
flowchart TD
    A["① 私库访问权限<br/>仅 agent-matrix · Contents 只读"] --> C
    B["② 发行仓库环境<br/>windows-release · 仅 main"] --> C
    C["③ 在环境内填两项 secrets<br/>源码令牌 / Google 桌面注册"]
    C --> D["准备完成 · 等待维护者手动运行"]
```

图中只显示字段名。填写位置与按钮可对照 GitHub 官方图示。[令牌创建说明](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token) · [环境设置](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments) · [环境密钥图示](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets#creating-secrets-for-an-environment)

## 五项发布边界

| 要求 | 工作流怎样落实 |
| --- | --- |
| 公开日志 | 正常日志只显示步骤、通过或失败、经校验的提交、版本、大小和摘要。源码检出、依赖安装、测试、构建、冒烟的子进程输出均丢弃，失败只给出阶段和退出码。拒绝调试模式。为认证头和 Google 注册字段单独注册 mask；两项 secret 分阶段注入。Google 的临时文件仅保留 Desktop 注册必需字段，构建结束即清理。需要诊断时在私有环境复现。 |
| 私有源码和产物 | 源码浅检出到临时 VM，公开仓库只存发布脚本。无 Actions artifact、缓存或源码推送。构建和实际安装后各执行保护检查，上传白名单固定为版本化 exe 与其校验文件。GitHub 自带的源码归档来自这个公开发行仓库。客户端包含可运行字节码、前端静态资源及桌面 OAuth 注册信息，持有 exe 者可检查这些内容。客户端内只能使用可分发的桌面注册，绝不能放服务端凭据、用户访问令牌或刷新令牌。 |
| 安装包来源 | 输入可为 `main`、`release-X.Y.Z` 或上述分支当前指向的完整 40 位 SHA。先解析远端提交，再按完整 SHA 检出，核对 Git HEAD。安装后再次读取 `BUILD.json` 核对版本、架构和同一 SHA。草稿中的公开 tag 归属本发行仓库，草稿说明另记产品来源提交。 |
| 谁能运行 | 只监听手动触发。作业核对公开库身份、仓库 ID、默认分支、所有者账号 ID 和本次触发人；fork、PR、push、定时器均不能启动这一作业。其他写入者即使能看到 GitHub 的运行按钮，也不能启动有权限的作业。环境的 main 分支规则是额外的服务器端限制。 |
| 最小权限 | 私库 PAT 只用于解析与获取 Git 对象，不写入 Git 配置文件；单测、构建和冒烟不继承 PAT。上传使用 GitHub 为本次作业签发的本仓库 `GITHUB_TOKEN`，仅授予 `contents: write`。无需公开库 PAT。到期时本人替换环境内的只读令牌。 |

## 获准运行之后

在 Actions 页选 **Prepare Windows draft**，工作流分支选 **main**。若要打指定版本，`ref` 优先填发布分支当时的完整提交号；`unit` 默认开启。相同项目的发布串行进行。校验覆盖构建目录与已安装目录的隔离启动、虚构账号、创建事项和中文读回。外观像素对比、九步引导和厂商扫码属于专项验收，本工作流的冒烟结果不能替代这些项目。

草稿使用独立 tag；只上传两项资产，逐一回读 GitHub 的大小及 SHA-256，并核对草稿状态。不会覆盖既有发版、修改 latest 或发布到镜像。只有草稿发布后公众才可下载；有写权限的协作者可提前访问草稿。工作流配置就绪与首轮 Windows 已通过是两个独立状态。

## 成本与替代方案

**现有的公开发行仓库。** GitHub 对公开仓库的标准托管 runner 免费；大型 runner 的规则不同。这里构建的是该仓库实际发布的同一产品。Actions 条款要求托管运行与所在仓库项目的生产、测试、部署或发布有关，过量使用仍可能受限。如果账号整体受限，应按 GitHub 给出的账号状态处理。定价文档无法证明具体账号当前可调度。[GitHub Actions 计费](https://docs.github.com/en/actions/concepts/billing-and-usage) · [GitHub Actions 使用条款](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions)

**本机 Windows 虚拟机。** 已有可用 x64 电脑、Windows 许可和磁盘时，可在干净快照内直接执行原构建与安装冒烟，新增 CI 分钟费用为零。需自行维护 Python 3.12 x64、.NET SDK、Inno Setup 6、PowerShell 7 和 Edge。Apple 芯片 Mac 上的 Windows 11 ARM 可仿真 x64 应用；交付 x64 安装包时，仍应保留原生 x64 Windows 的实装证据。[微软的 ARM 仿真说明](https://learn.microsoft.com/en-us/windows/arm/apps-on-arm-x86-emulation)

**按小时租 Windows 云主机。** 以含 Windows Server 许可和公网 IPv4 的 AWS Lightsail 为例，4 GB / 8 GB 档月封顶分别为 44 / 74 美元，按约 730 小时折算约 **0.06 / 0.10 美元每小时**。这是估算，地区、税费、快照和超额流量另计。实例即使关机仍计费，释放实例才结束其计费。此方案需要自行安装工具并保留安装实测证据。[Windows 实例规格和价格](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html) · [AWS 按小时计费和停止条件](https://aws.amazon.com/lightsail/faq/)

**Azure Pipelines。** 支持私有项目使用 Microsoft-hosted Windows agent。启用免费并行作业后，每月 1,800 分钟、一个并发作业、每次最多 60 分钟。新组织须先取得免费额度，适合需要私有日志且可以等待开通的团队。[免费额度与开通条件](https://learn.microsoft.com/en-us/azure/devops/pipelines/licensing/concurrent-jobs?view=azure-devops) · [托管镜像](https://learn.microsoft.com/en-us/azure/devops/pipelines/agents/hosted?view=azure-devops)

**CircleCI。** Free 计划可用于私有仓库 Windows 构建。官方列出 30,000 credits，Windows Medium 按 40 credits/分钟计，若全用于这类机器，理论上约 **750 分钟**。应核对组织的实际额度、镜像可用性及是否启用了付费充值，再迁移安装验证脚本。[免费计划](https://circleci.com/pricing/) · [Windows 单价](https://circleci.com/pricing/price-list/)
