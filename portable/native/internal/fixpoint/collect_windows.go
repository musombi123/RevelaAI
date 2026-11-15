//go:build windows

package fixpoint

import (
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

const windowsSnapshotScript = "$ErrorActionPreference='Stop'; $os=Get-CimInstance Win32_OperatingSystem; $vol=@(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { [pscustomobject]@{device=$_.DeviceID; filesystem=$_.FileSystem; total_bytes=[uint64]$_.Size; free_bytes=[uint64]$_.FreeSpace} }); [pscustomobject]@{os_version=($os.Caption + ' ' + $os.Version + ' build ' + $os.BuildNumber); memory_total_bytes=[uint64]$os.TotalVisibleMemorySize*1024; memory_free_bytes=[uint64]$os.FreePhysicalMemory*1024; volumes=$vol} | ConvertTo-Json -Depth 4 -Compress"

type windowsPayload struct {
	OSVersion        string   `json:"os_version"`
	MemoryTotalBytes uint64   `json:"memory_total_bytes"`
	MemoryFreeBytes  uint64   `json:"memory_free_bytes"`
	Volumes          []Volume `json:"volumes"`
}

func Collect() (Snapshot, error) {
	host, err := os.Hostname()
	if err != nil { host = "unavailable" }
	snapshot := Snapshot{
		CollectedAt: time.Now().UTC(), Hostname: host, OS: runtime.GOOS,
		Architecture: runtime.GOARCH, CPUCores: runtime.NumCPU(),
		Volumes: []Volume{}, Warnings: []string{},
	}
	powershell, err := exec.LookPath("powershell.exe")
	if err != nil {
		powershell, err = exec.LookPath("pwsh.exe")
	}
	if err != nil {
		snapshot.Warnings = append(snapshot.Warnings, "PowerShell was not found; Windows OS, memory and volume telemetry could not be collected.")
		return snapshot, nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", windowsSnapshotScript)
	cmd.Env = []string{"SystemRoot=" + os.Getenv("SystemRoot"), "WINDIR=" + os.Getenv("WINDIR"), "PATH=" + os.Getenv("PATH")}
	output, err := cmd.Output()
	if ctx.Err() != nil { return snapshot, fmt.Errorf("Windows inventory timed out: %w", ctx.Err()) }
	if err != nil { return snapshot, errors.New("Windows inventory command failed; no system changes were made") }
	if len(output) > 128*1024 { return snapshot, errors.New("Windows inventory response exceeded 128 KiB") }
	var payload windowsPayload
	decoder := json.NewDecoder(strings.NewReader(string(output)))
	if err := decoder.Decode(&payload); err != nil { return snapshot, fmt.Errorf("decode Windows inventory: %w", err) }
	snapshot.OSVersion = payload.OSVersion
	snapshot.MemoryTotalBytes = payload.MemoryTotalBytes
	snapshot.MemoryFreeBytes = payload.MemoryFreeBytes
	if payload.Volumes != nil { snapshot.Volumes = payload.Volumes }
	if snapshot.OSVersion == "" { snapshot.Warnings = append(snapshot.Warnings, "Windows version metadata was unavailable.") }
	return snapshot, nil
}
