param([Parameter(Mandatory = $true)][string]$OutDir)

Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$samples = @(
    @{ Name = "david_a"; Voice = "Microsoft David Desktop"; Rate = 0;  Text = "My voice is my key. I am speaking live right now." },
    @{ Name = "david_b"; Voice = "Microsoft David Desktop"; Rate = 0;  Text = "Please open my profile and greet me today." },
    @{ Name = "david_c"; Voice = "Microsoft David Desktop"; Rate = -1; Text = "The quick brown fox jumps over the lazy dog." },
    @{ Name = "zira_a";  Voice = "Microsoft Zira Desktop";  Rate = 0;  Text = "My voice is my key. I am speaking live right now." },
    @{ Name = "zira_b";  Voice = "Microsoft Zira Desktop";  Rate = 0;  Text = "Please open my profile and greet me today." },
    @{ Name = "zira_c";  Voice = "Microsoft Zira Desktop";  Rate = -1; Text = "The quick brown fox jumps over the lazy dog." },
    @{ Name = "hazel_a"; Voice = "Microsoft Hazel Desktop"; Rate = 0;  Text = "My voice is my key. I am speaking live right now." },
    @{ Name = "hazel_b"; Voice = "Microsoft Hazel Desktop"; Rate = 0;  Text = "Please open my profile and greet me today." },
    @{ Name = "hazel_c"; Voice = "Microsoft Hazel Desktop"; Rate = -1; Text = "The quick brown fox jumps over the lazy dog." },
    @{ Name = "david_d"; Voice = "Microsoft David Desktop"; Rate = 1;  Text = "Good morning. Please tell me the weather and my first meeting." },
    @{ Name = "david_e"; Voice = "Microsoft David Desktop"; Rate = -2; Text = "The account owner has a calm and steady voice when speaking clearly." },
    @{ Name = "zira_d";  Voice = "Microsoft Zira Desktop";  Rate = 1;  Text = "Good morning. Please tell me the weather and my first meeting." },
    @{ Name = "zira_e";  Voice = "Microsoft Zira Desktop";  Rate = -2; Text = "The account owner has a calm and steady voice when speaking clearly." },
    @{ Name = "hazel_d"; Voice = "Microsoft Hazel Desktop"; Rate = 1;  Text = "Good morning. Please tell me the weather and my first meeting." },
    @{ Name = "hazel_e"; Voice = "Microsoft Hazel Desktop"; Rate = -2; Text = "The account owner has a calm and steady voice when speaking clearly." }
)

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
foreach ($sample in $samples) {
    $synth.SelectVoice($sample.Voice)
    $synth.Rate = $sample.Rate
    $path = Join-Path $OutDir ($sample.Name + ".wav")
    $synth.SetOutputToWaveFile($path)
    $synth.Speak($sample.Text)
    $synth.SetOutputToNull()
}
$synth.Dispose()
Write-Output ("Wrote " + $samples.Count + " files to " + $OutDir)
