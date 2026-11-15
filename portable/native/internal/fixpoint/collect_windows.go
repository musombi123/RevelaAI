//go:build windows

package fixpoint

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"time"
)

type cappedBuffer struct { buffer bytes.Buffer }

func (b *cappedBuffer) Write(p []byte) (int, error) {
	if b.buffer.Len()+len(p) > 128*1024 { return 0, errors.New("Windows inventory response exceeded 128 KiB") }
	return b.buffer.Write(p)
}

const windowsSnapshotScript = `
$ErrorActionPreference='Stop'; $os=Get-CimInstance Win32_OperatingSystem; $vol=@(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { [pscustomobject]@{device=$_.DeviceID; filesystem=$_.FileSystem; total_bytes=[uint64]$_.Size; free_bytes=[uint64]$_.FreeSpace} }); $events=@(); $warnings=@(); $adapters=@(); $services=@(); try { foreach($adapter in @(Get-NetAdapter -Physical -ErrorAction Stop)) { $ip=Get-NetIPConfiguration -InterfaceIndex $adapter.ifIndex -ErrorAction SilentlyContinue; $dns=Get-DnsClientServerAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue; $adapters += [pscustomobject]@{name=$adapter.Name; description=$adapter.InterfaceDescription; status=[string]$adapter.Status; ipv4=@($ip.IPv4Address | ForEach-Object {$_.IPAddress}); gateways=@($ip.IPv4DefaultGateway | ForEach-Object {$_.NextHop}); dns_servers=@($dns.ServerAddresses)} } } catch { $warnings += ('Network adapter inventory unavailable: ' + $_.Exception.GetType().Name) }; try { $serviceFilter="Name='RpcSs' OR Name='EventLog' OR Name='BFE' OR Name='WinDefend' OR Name='wuauserv' OR Name='Dhcp' OR Name='Dnscache' OR Name='LanmanWorkstation'"; $services=@(Get-CimInstance -ClassName Win32_Service -Filter $serviceFilter -ErrorAction Stop | ForEach-Object { [pscustomobject]@{name=$_.Name; state=$_.State; start_mode=$_.StartMode} }) } catch { $warnings += ('Windows service inventory unavailable: ' + $_.Exception.GetType().Name) }; foreach($logName in @('System','Application')) { try { $items=@(Get-WinEvent -FilterHashtable @{LogName=$logName; Level=@(1,2); StartTime=(Get-Date).AddHours(-24)} -MaxEvents 20 -ErrorAction Stop | ForEach-Object { [pscustomobject]@{log=$logName; provider=$_.ProviderName; event_id=[uint16]$_.Id; level=[uint8]$_.Level; time_created=$_.TimeCreated.ToUniversalTime().ToString('o')} }); $events += $items } catch { if ($_.FullyQualifiedErrorId -notlike '*NoMatchingEventsFound*') { $warnings += ($logName + ' event log unavailable: ' + $_.Exception.GetType().Name) } } }; [pscustomobject]@{os_version=($os.Caption + ' ' + $os.Version + ' build ' + $os.BuildNumber); memory_total_bytes=[uint64]$os.TotalVisibleMemorySize*1024; memory_free_bytes=[uint64]$os.FreePhysicalMemory*1024; volumes=$vol; recent_errors=@($events); network_adapters=@($adapters); services=@($services); warnings=@($warnings)} | ConvertTo-Json -Depth 5 -Compress
`

type windowsPayload struct {
	OSVersion        string   `json:"os_version"`
	MemoryTotalBytes uint64   `json:"memory_total_bytes"`
	MemoryFreeBytes  uint64   `json:"memory_free_bytes"`
	Volumes          []Volume `json:"volumes"`
	RecentErrors     []EventRecord `json:"recent_errors"`
	NetworkAdapters  []NetworkAdapter `json:"network_adapters"`
	Services         []ServiceStatus `json:"services"`
	Warnings         []string `json:"warnings"`
}

func Collect() (Snapshot, error) {
	host, err := os.Hostname()
	if err != nil { host = "unavailable" }
	snapshot := Snapshot{
		CollectedAt: time.Now().UTC(), Hostname: host, OS: runtime.GOOS,
		Architecture: runtime.GOARCH, CPUCores: runtime.NumCPU(),
		Volumes: []Volume{}, NetworkAdapters: []NetworkAdapter{}, Services: []ServiceStatus{}, Warnings: []string{},
	}
	powershell, err := exec.LookPath("powershell.exe")
	if err != nil {
		powershell, err = exec.LookPath("pwsh.exe")
	}
	if err != nil {
		snapshot.Warnings = append(snapshot.Warnings, "PowerShell was not found; Windows OS, memory and volume telemetry could not be collected.")
		return snapshot, nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", windowsSnapshotScript)
	cmd.Env = []string{"SystemRoot=" + os.Getenv("SystemRoot"), "WINDIR=" + os.Getenv("WINDIR"), "PATH=" + os.Getenv("PATH")}
	var output cappedBuffer
	cmd.Stdout = &output
	if err := cmd.Run(); ctx.Err() != nil { return snapshot, fmt.Errorf("Windows inventory timed out: %w", ctx.Err()) } else if err != nil {
		if strings.Contains(err.Error(), "128 KiB") { return snapshot, err }
		return snapshot, errors.New("Windows inventory command failed; no system changes were made")
	}
	var payload windowsPayload
	decoder := json.NewDecoder(strings.NewReader(output.buffer.String()))
	if err := decoder.Decode(&payload); err != nil { return snapshot, fmt.Errorf("decode Windows inventory: %w", err) }
	snapshot.OSVersion = payload.OSVersion
	snapshot.MemoryTotalBytes = payload.MemoryTotalBytes
	snapshot.MemoryFreeBytes = payload.MemoryFreeBytes
	if payload.Volumes != nil { snapshot.Volumes = payload.Volumes }
	if payload.RecentErrors != nil { snapshot.RecentErrors = payload.RecentErrors }
	if payload.NetworkAdapters != nil { snapshot.NetworkAdapters = payload.NetworkAdapters }
	if payload.Services != nil { snapshot.Services = payload.Services }
	snapshot.Warnings = append(snapshot.Warnings, payload.Warnings...)
	if snapshot.OSVersion == "" { snapshot.Warnings = append(snapshot.Warnings, "Windows version metadata was unavailable.") }
	return snapshot, nil
}
