<#
  BearPi-Pico H3863 (Hi3863) —— SLE 例程一键编译脚本

  用法（在本文件所在目录的 PowerShell 里执行）：
      powershell -ExecutionPolicy Bypass -File .\build_sle.ps1

  可选参数：
      -SdkDir "C:\sparklink\sdk\bearpi-pico_h3863-master"   指定 SDK 目录
      -Sample SLE_UART_1_VS_8|SLE_UART|SLE_GATEWAY          选择例程（默认 1主8从）
#>
param(
  [string]$SdkDir = '',
  [string]$Sample = 'SLE_UART_1_VS_8'
)

$ErrorActionPreference = 'Continue'

# 自动查找 SDK：优先短英文路径，最后才回退到中文路径
if (-not $SdkDir) {
  $candidates = @(
    'D:\s',
    'C:\Users\31144\sle',
    'C:\sparklink\sdk\bearpi-pico_h3863-master',
    'C:\Users\31144\Desktop\星闪项目\bearpi-pico_h3863-master'
  )
  foreach ($c in $candidates) {
    if (Test-Path (Join-Path $c 'build.py')) { $SdkDir = $c; break }
  }
}

function Say($m, $c = 'Gray') { Write-Host $m -ForegroundColor $c }

Say "==============================================" 'Cyan'
Say "  BearPi-Pico H3863  编译助手" 'Cyan'
Say "==============================================" 'Cyan'

# ---------- 1. 校验 SDK ----------
if (-not (Test-Path (Join-Path $SdkDir 'build.py'))) {
  Say "找不到 SDK: $SdkDir\build.py" 'Red'
  Say "请用 -SdkDir 指定正确的 SDK 路径" 'Yellow'
  exit 1
}
Say "SDK: $SdkDir" 'Green'
if ($SdkDir -match '[^\x00-\x7F]') {
  Say "警告: SDK 路径含中文/全角字符, cmake 和 gcc 可能因此报错。" 'Yellow'
  Say "      建议移到纯英文路径(例如 C:\sle\bearpi-pico_h3863-master)后重跑。" 'Yellow'
  Say "      继续执行, 若编译失败优先怀疑这个原因..." 'Yellow'
}

# ---------- 2. Python 依赖 ----------
Say "`n[1/5] 检查 Python 依赖" 'Cyan'
$needPip = $false
try {
  python -c "import kconfiglib, pycparser" 2>$null
  if ($LASTEXITCODE -ne 0) { $needPip = $true }
} catch { $needPip = $true }

if ($needPip) {
  Say "  缺 kconfiglib / pycparser, 用阿里云镜像安装..." 'Yellow'
  python -m pip install --user -i https://mirrors.aliyun.com/pypi/simple/ kconfiglib pycparser
  python -c "import kconfiglib, pycparser" 2>$null
  if ($LASTEXITCODE -ne 0) {
    Say "  安装失败, 请手动执行:" 'Red'
    Say "  python -m pip install --user -i https://mirrors.aliyun.com/pypi/simple/ kconfiglib pycparser" 'Red'
    exit 1
  }
}
Say "  OK" 'Green'

# ---------- 3. cmake / ninja / make ----------
Say "`n[2/5] 检查构建工具 (cmake / ninja / make)" 'Cyan'

function RefreshPath {
  $m = [Environment]::GetEnvironmentVariable('PATH', 'Machine')
  $u = [Environment]::GetEnvironmentVariable('PATH', 'User')
  $env:PATH = "$m;$u"
}

if (-not (Get-Command cmake -ErrorAction SilentlyContinue)) {
  Say "  缺 cmake, 用 winget 安装..." 'Yellow'
  winget install --id Kitware.CMake -e --accept-source-agreements --accept-package-agreements --disable-interactivity
  RefreshPath
}
if (-not (Get-Command ninja -ErrorAction SilentlyContinue)) {
  Say "  缺 ninja, 用 winget 安装..." 'Yellow'
  winget install --id Ninja-build.Ninja -e --accept-source-agreements --accept-package-agreements --disable-interactivity
  RefreshPath
}

$hasCmake = [bool](Get-Command cmake -ErrorAction SilentlyContinue)
$hasNinja = [bool](Get-Command ninja -ErrorAction SilentlyContinue)
$hasMake  = [bool](Get-Command make  -ErrorAction SilentlyContinue)
Say ("  cmake={0}  ninja={1}  make={2}" -f $hasCmake, $hasNinja, $hasMake)

if (-not $hasCmake) {
  Say "  cmake 仍不可用: 请手动安装 https://cmake.org/download/ 并勾选加入 PATH" 'Red'
  exit 1
}
if (-not ($hasNinja -or $hasMake)) {
  Say "  ninja 和 make 都没有: 请安装其中之一" 'Red'
  exit 1
}

# ---------- 4. 选择例程 ----------
Say "`n[3/5] 配置例程: $Sample" 'Cyan'

$cfgMap = @{
  'SLE_UART_1_VS_8' = 'CONFIG_SAMPLE_SUPPORT_SLE_UART_1_VS_8'
  'SLE_UART'        = 'CONFIG_SAMPLE_SUPPORT_SLE_UART'
  'SLE_GATEWAY'     = 'CONFIG_SAMPLE_SUPPORT_SLE_GETAWAY'
  'BLE_UART'        = 'CONFIG_SAMPLE_SUPPORT_BLE_UART'
}
if (-not $cfgMap.ContainsKey($Sample)) { Say "未知例程: $Sample" 'Red'; exit 1 }
$symbol = $cfgMap[$Sample]

$cfgPath = Join-Path $SdkDir 'build\config\target_config\ws63\menuconfig\acore\ws63_liteos_app.config'
if (-not (Test-Path $cfgPath)) { Say "找不到默认配置: $cfgPath" 'Red'; exit 1 }

$bak = "$cfgPath.bak"
if (-not (Test-Path $bak)) {
  Copy-Item -LiteralPath $cfgPath -Destination $bak
  Say "  已备份原配置 -> ws63_liteos_app.config.bak" 'Green'
}

$lines = Get-Content -LiteralPath $cfgPath
$out = New-Object System.Collections.Generic.List[string]
$seenParent = $false
foreach ($line in $lines) {
  if ($line -match '^\s*#?\s*CONFIG_ENABLE_PRODUCTS_SAMPLE') {
    if (-not $seenParent) {
      $out.Add('CONFIG_ENABLE_PRODUCTS_SAMPLE=y')
      $out.Add("$symbol=y")
      $seenParent = $true
    }
    continue
  }
  if ($line -match "^\s*#?\s*$symbol") { continue }
  $out.Add($line)
}
if (-not $seenParent) {
  $out.Add('CONFIG_ENABLE_PRODUCTS_SAMPLE=y')
  $out.Add("$symbol=y")
}
Set-Content -LiteralPath $cfgPath -Value $out -Encoding UTF8
Say "  已启用 $symbol" 'Green'

# ---------- 5. 编译 ----------
Say "`n[4/5] 开始编译 ws63-liteos-app (首次约 5-15 分钟, 请耐心等)" 'Cyan'
$logPath = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'build_log.txt'

# 关键：Windows 命令行上限 32767 字符，SDK 的 -I 列表极长，强制 ninja 用响应文件
$env:CMAKE_NINJA_FORCE_RESPONSE_FILE = 'ON'

Push-Location $SdkDir
& python build.py ws63-liteos-app 2>&1 | Tee-Object -FilePath $logPath
$code = $LASTEXITCODE
Pop-Location

Say "`n[5/5] 结果" 'Cyan'
Say "  退出码: $code"
Say "  日志: $logPath"

if ($code -eq 0) {
  $fw = Join-Path $SdkDir 'output\ws63\fwpkg\ws63-liteos-app\ws63-liteos-app_all.fwpkg'
  if (Test-Path $fw) {
    $sz = [math]::Round((Get-Item $fw).Length / 1MB, 2)
    Say "  固件: $fw  ($sz MB)" 'Green'
    Say "`n下一步: HiBurn / HiSpark Studio -> 选 COM4 -> 921600 -> Upload -> 按板上 Reset" 'Yellow'
  } else {
    Say "  编译成功但没找到 fwpkg, 检查 output 目录" 'Yellow'
  }
} else {
  Say "  编译失败, 把 build_log.txt 交给 AI 助手分析" 'Red'
}




