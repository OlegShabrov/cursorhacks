# Fullscreen color overlay for agent task state (trafficlight).
# yellow = work in progress (privacy screen while agent runs)
# red    = user attention required
# green  = task completed successfully
# Stays visible until dismissed by click or any key.
# Starting a new color replaces any existing trafficlight overlay.

param(
    [Parameter(Position = 0)]
    [ValidateSet('yellow', 'red', 'green')]
    [string]$Color = 'yellow'
)

$ErrorActionPreference = 'Stop'

$currentPid = $PID
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object {
        $_.CommandLine -like '*trafficlight.ps1*' -and
        $_.ProcessId -ne $currentPid
    } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$rgb = switch ($Color) {
    'yellow' { @{ R = 234; G = 179; B = 8   } }
    'red'    { @{ R = 239; G = 68;  B = 68  } }
    'green'  { @{ R = 34;  G = 197; B = 94  } }
}

$form = New-Object System.Windows.Forms.Form
$form.Text = 'trafficlight'
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
$form.WindowState = [System.Windows.Forms.FormWindowState]::Maximized
$form.TopMost = $true
$form.ShowInTaskbar = $false
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
$form.BackColor = [System.Drawing.Color]::FromArgb($rgb.R, $rgb.G, $rgb.B)
$form.Opacity = 0.92
$form.KeyPreview = $true
$form.Cursor = [System.Windows.Forms.Cursors]::Hand

foreach ($screen in [System.Windows.Forms.Screen]::AllScreens) {
    if ($screen.Primary) {
        $form.Bounds = $screen.Bounds
        break
    }
}

if ($form.Bounds.Width -le 0) {
    $form.Bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
}

$dismiss = {
    $form.Close()
}

$form.Add_Click($dismiss)
$form.Add_MouseDown($dismiss)
$form.Add_KeyDown($dismiss)
$form.Add_Shown({
    $form.Activate()
    $form.BringToFront()
    $form.Focus()
})

[System.Windows.Forms.Application]::EnableVisualStyles()
[System.Windows.Forms.Application]::Run($form)
$form.Dispose()
