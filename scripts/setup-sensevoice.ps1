param(
    [string]$PypiIndex = "https://mirrors.aliyun.com/pypi/simple"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = ".sensevoice-venv\Scripts\python.exe"
$SpeakerModel = "E:\dsharness\models\wespeaker_zh_cnceleb_resnet34.onnx"

if (-not (Test-Path -LiteralPath $Python)) {
    if (-not (Test-Path -LiteralPath ".pipecat-venv\Scripts\python.exe")) {
        throw "Python 3.12 from .pipecat-venv is required to create .sensevoice-venv."
    }
    & ".pipecat-venv\Scripts\python.exe" -m venv .sensevoice-venv
}

& $Python -c "import torch, funasr, kaldi_native_fbank, sherpa_onnx" 2>$null
if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $SpeakerModel)) {
    Write-Host "SenseVoice environment already installed."
    exit 0
}

& $Python -m pip install --upgrade pip
& $Python -m pip install --index-url "https://download.pytorch.org/whl/cpu" torch
& $Python -m pip install --index-url $PypiIndex `
    "funasr==1.4.14" `
    "kaldi-native-fbank" `
    "sherpa-onnx"

if (-not (Test-Path -LiteralPath $SpeakerModel)) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $SpeakerModel) | Out-Null
    Invoke-WebRequest -UseBasicParsing `
        -Uri "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_zh_cnceleb_resnet34.onnx" `
        -OutFile $SpeakerModel
}
Write-Host "SenseVoice environment installed."
