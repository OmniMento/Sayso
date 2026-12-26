#Requires -Version 7.4
[CmdletBinding()]
param([switch] $Publish)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repo = $env:GITHUB_REPOSITORY
$versionPattern = '(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
$requested = $env:REQUESTED_VERSION
$bump = 'patch'
$runNumber = $env:GITHUB_RUN_NUMBER
$nightly = $env:GITHUB_EVENT_NAME -ceq 'schedule'

if (!$env:GH_TOKEN -or !$repo) { throw 'Run this script with the GitHub Actions release token and repository.' }
if ($env:GITHUB_REF -cne 'refs/heads/main' -or $runNumber -notmatch '^[1-9][0-9]*\z') {
    throw 'Run this script from the Windows release workflow on main.'
}
if (($requested -or $Publish) -and $requested -cnotmatch "^$versionPattern\z") {
    throw 'Use a stable version such as 0.1.0.'
}
$sourceCommit = git rev-parse HEAD
$releaseJson = gh api "repos/$repo/releases?per_page=100" --paginate --slurp
$releases = ($releaseJson -join "`n") | ConvertFrom-Json -NoEnumerate
# Keep release versions increasing after moving distribution into this repository.
$highest = [version]'0.0.4'
$highestPublished = $highest
$lastPublishedCommit = $null
$ownRelease = $null
$newerRunPublished = $false

foreach ($page in $releases) {
    foreach ($release in $page) {
        if ($release.tag_name -cnotmatch "^v$versionPattern\z") { continue }
        $version = [version]$release.tag_name.Substring(1)
        $releaseCommit = $null
        # Old releases only have a run marker. Keep both markers when editing notes.
        if ($release.body -cmatch '(?:<!-- sayso-release-source: ([0-9a-f]{40}) -->\s*)?<!-- sayso-release-run: ([1-9][0-9]*) -->\s*\z') {
            $releaseCommit = $Matches[1]
            if ($Matches[2] -eq $runNumber) {
                $ownRelease = $release
                continue
            }
            if (!$release.draft -and [long]$Matches[2] -gt [long]$runNumber) {
                # Defer this check until we know whether this run already published.
                $newerRunPublished = $true
            }
        }
        if ($version -gt $highest) { $highest = $version }
        if (!$release.draft -and $version -gt $highestPublished) {
            $highestPublished = $version
            $lastPublishedCommit = $releaseCommit
        }
    }
}

if ($ownRelease -and !$ownRelease.draft) {
    Write-Host "$($ownRelease.tag_name) is already published."
    return
}
if (!$ownRelease -and !$Publish -and $env:GITHUB_EVENT_NAME -ceq 'push') {
    # A push is trusted, but only an exact PR merge into main can request an immediate release.
    $pullRequest = $null
    for ($attempt = 0; $attempt -lt 3; $attempt++) {
        if ($attempt -gt 0) { Start-Sleep -Seconds 2 }
        $pulls = gh api "repos/$repo/commits/$sourceCommit/pulls" --paginate --jq '.[]'
        $pullRequest = $pulls | ForEach-Object { ConvertFrom-Json -InputObject $_ } | Where-Object {
            $_.merged_at -and $_.base.ref -ceq 'main' -and $_.merge_commit_sha -ceq $sourceCommit
        } | Select-Object -First 1
        if ($pullRequest) { break }
    }
    $minor = 'release:minor' -in $pullRequest.labels.name
    $major = 'release:major' -in $pullRequest.labels.name
    if ($minor -and $major) { throw 'Choose either release:minor or release:major.' }
    if (!$minor -and !$major) {
        Write-Host 'No minor or major release label for this merge. Waiting for the nightly release.'
        return
    }
    $bump = if ($major) { 'major' } else { 'minor' }
}
if ($nightly -and !$Publish -and $sourceCommit -ceq $lastPublishedCommit) {
    Write-Host "Skipping nightly release: main is unchanged since v$highestPublished."
    return
}
if ($newerRunPublished) {
    throw 'A newer workflow run already published. Release from current main instead.'
}

if ($ownRelease) {
    $selected = $ownRelease.tag_name.Substring(1)
    if ([version]$selected -le $highestPublished -or ($requested -and $requested -cne $selected)) {
        throw "Draft $($ownRelease.tag_name) no longer matches a publishable version for this run."
    }
} else {
    $tags = gh api "repos/$repo/tags?per_page=100" --paginate --jq '.[].name'
    foreach ($tag in $tags) {
        if ($tag -cmatch "^v$versionPattern\z" -and [version]$tag.Substring(1) -gt $highest) {
            $highest = [version]$tag.Substring(1)
        }
    }
    $selected = if ($requested) {
        $requested
    } else {
        switch ($bump) {
            'major' { "$($highest.Major + 1).0.0" }
            'minor' { "$($highest.Major).$($highest.Minor + 1).0" }
            default { "$($highest.Major).$($highest.Minor).$($highest.Build + 1)" }
        }
    }
    if ([version]$selected -le $highest) { throw "The release version must be newer than v$highest." }
}

if (!$Publish) {
    Write-Host "Selected release v$selected."
    "version=$selected" >> $env:GITHUB_OUTPUT
    return
}

$installer = 'Releases/Sayso-Setup.exe'
$feed = 'Releases/releases.win.json'
$package = "Releases/OmniMento.Sayso-$selected-full.nupkg"
foreach ($asset in @($installer, $feed, $package)) {
    if (!(Test-Path -LiteralPath $asset -PathType Leaf)) { throw "Missing $asset." }
}
$tag = "v$selected"
if (!$ownRelease) {
    $notesFile = Join-Path $env:RUNNER_TEMP 'sayso-release-notes.md'
    $signingPolicy = "[Code signing policy](https://github.com/$repo/blob/$sourceCommit/README.md#code-signing-policy)"
    "$($env:RELEASE_NOTES)`n`n$signingPolicy`n`n<!-- sayso-release-source: $sourceCommit -->`n<!-- sayso-release-run: $runNumber -->" |
        Set-Content -LiteralPath $notesFile -Encoding utf8
    gh release create $tag --repo $repo --target $sourceCommit --draft --title "Sayso $selected" --notes-file $notesFile
}
gh release upload $tag $installer $feed $package --repo $repo --clobber
gh release edit $tag --repo $repo --draft=false --latest
