# Foreground only; prepares yesterday before the opening execution window.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$DailyProfile,
    [Parameter(Mandatory=$true)][string]$ActionsReview,
    [ValidateRange(5,60)][int]$IntervalSeconds = 10
)
$ErrorActionPreference = 'Stop'
$entry = Join-Path $PSScriptRoot 'daily.ps1'
$zone = [TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')
$preparedDay = ''
$completedDay = ''
$snapshot = ''
while ($true) {
    $now = [TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow, $zone)
    $day = $now.ToString('yyyy-MM-dd')
    $clock = $now.ToString('HH:mm:ss')
    $weekday = $now.DayOfWeek -notin @([DayOfWeek]::Saturday, [DayOfWeek]::Sunday)
    if ($weekday -and $clock -ge '09:20:00' -and $clock -lt '09:31:00' -and $completedDay -ne $day) {
        try {
            if ($preparedDay -ne $day) {
                $end = $now.AddDays(-1).ToString('yyyy-MM-dd')
                $download = & $entry fetch --end $end --download --profile $DailyProfile
                if ($LASTEXITCODE -ne 0) { throw 'QMT download/calendar validation failed' }
                $downloaded = ($download | Out-String | ConvertFrom-Json).data
                $reviewed = & $entry attach-actions --data $downloaded --actions-review $ActionsReview --profile $DailyProfile
                if ($LASTEXITCODE -ne 0) { throw 'Corporate-action review is missing or out of date' }
                $snapshot = ($reviewed | Out-String | ConvertFrom-Json).data
                & $entry mark-close --data $snapshot --profile $DailyProfile
                if ($LASTEXITCODE -ne 0) { throw 'Previous close marking/risk check failed' }
                $preparedDay = $day
            }
            if ($clock -ge '09:30:00') {
                & $entry paper --data $snapshot --profile $DailyProfile
                if ($LASTEXITCODE -eq 0) { $completedDay = $day }
            }
        } catch {
            Write-Warning $_.Exception.Message
        }
    }
    Start-Sleep -Seconds $IntervalSeconds
}
