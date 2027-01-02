<#
.SYNOPSIS
执行 SellerFlow PostgreSQL 自动备份与隔离恢复校验。

.DESCRIPTION
供运维显式注册的 Windows 计划任务调用。脚本本身不打印或保存数据库 URL，
只执行项目内已有的 scheduled-run 入口；失败时返回非零退出码，便于计划任务告警。
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 50)]
    [int]$Keep = 7
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot

# 不自动注册或修改系统计划任务；连接配置由 Python 入口按项目约定加载。
# 输出目录、运行锁和状态文件由 Python 入口在 artifacts/backups 下维护。
& uv run --frozen python -m sellerflow.db_backup scheduled-run --output-dir 'artifacts/backups' --keep $Keep
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
exit 0
