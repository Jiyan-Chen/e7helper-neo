# B14j1：国际服分片采集一轮（赛季结束后 / 自由赛季期间补采用）。先问用户再跑。
# 用法（在 engine/ 下）：powershell -ExecutionPolicy Bypass -File tools/rta_crawl_shards.ps1 [-Shards 3] [-RefreshHours 12] [-Season pvp_rta_ss21] [-MaxRequests 0]
# - 玩家队列按 -Season 的；玩家最近 100 场里别的赛季的对局（自由赛季 pvp_rta_ss21f 等）也照样入库，带各自的赛季标记。
# - k 个进程各管「玩家编号 % k == i」的那一份，每个 --interval k：合计还是每秒最多 1 次请求。
# - 段位高的先采（--priority grade）。分片都结束后不带 --shard 再扫一遍收尾（别的分片后入队的玩家）。
# - 官方每天只把对局放到 15:00（UTC）为止，当天晚些时候才放出来：想采到某一天的对局，要等第二天再跑。
# - 国际服每人只留最近 100 场：自由赛季期间隔一两天跑一轮，不然打得多的玩家前面的对局会被挤掉。
# 日志在采集库旁边的 logs\crawl-<时间>-<i>.log，最后打印每个分片的汇总行。
param(
    [int]$Shards = 3,
    [double]$RefreshHours = 12,
    [string]$Season = "pvp_rta_ss21",
    [int]$MaxRequests = 0,  # 每个进程最多发几次请求，0 = 不限（试脚本时用）
    [string]$LogDir = "F:\e7helper-data\rta\logs"
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$Py = Join-Path (Get-Location) ".venv\Scripts\python.exe"
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd-HHmm"
$Common = @("-X", "utf8", "-m", "e7helper.cli", "rta", "crawl", "--server", "global", "--season", $Season,
            "--priority", "grade", "--refresh-hours", "$RefreshHours")
if ($MaxRequests -gt 0) { $Common += @("--max-requests", "$MaxRequests") }

$Procs = @()
foreach ($i in 0..($Shards - 1)) {
    $Log = Join-Path $LogDir "crawl-$Stamp-$i.log"
    $ArgList = $Common + @("--shard", "$i/$Shards", "--interval", "$Shards")
    $Procs += Start-Process -FilePath $Py -ArgumentList $ArgList -RedirectStandardOutput $Log `
        -RedirectStandardError "$Log.err" -NoNewWindow -PassThru
    Write-Host "分片 $i/$Shards → $Log"
}
$Procs | Wait-Process

# 收尾也用 Start-Process 重定向：Windows PowerShell 5.1 的 *> 会把日志写成 UTF-16
$Final = Join-Path $LogDir "crawl-$Stamp-final.log"
Start-Process -FilePath $Py -ArgumentList $Common -RedirectStandardOutput $Final `
    -RedirectStandardError "$Final.err" -NoNewWindow -Wait
foreach ($Log in (Get-ChildItem $LogDir -Filter "crawl-$Stamp-*.log")) {
    $Text = Get-Content $Log.FullName -Encoding utf8 -Raw
    $At = $Text.LastIndexOf("global [")
    if ($At -ge 0) { Write-Host "$($Log.Name)：$($Text.Substring($At, [Math]::Min(200, $Text.Length - $At)) -replace '\s+', ' ')" }
    else { Write-Host "$($Log.Name)：没有汇总行（看日志）" }
}
