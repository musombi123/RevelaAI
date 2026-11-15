//go:build !windows

package fixpoint

import (
	"os"
	"runtime"
	"time"
)

func Collect() (Snapshot, error) {
	host, err := os.Hostname()
	if err != nil { host = "unavailable" }
	return Snapshot{
		CollectedAt: time.Now().UTC(), Hostname: host, OS: runtime.GOOS,
		Architecture: runtime.GOARCH, CPUCores: runtime.NumCPU(),
		Volumes: []Volume{}, RecentErrors: []EventRecord{}, NetworkAdapters: []NetworkAdapter{}, Services: []ServiceStatus{}, Warnings: []string{
			"Detailed FixPoint host telemetry is currently implemented for Windows; this platform received a minimal host snapshot only.",
		},
	}, nil
}
