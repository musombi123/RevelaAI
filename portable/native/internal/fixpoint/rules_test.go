package fixpoint

import (
	"testing"
	"time"
)

func TestAssessReportsLowDiskAndMemory(t *testing.T) {
	now := time.Date(2026, 11, 15, 10, 0, 0, 0, time.UTC)
	report := Assess(Snapshot{
		CollectedAt: now, CPUCores: 4,
		MemoryTotalBytes: 16_000, MemoryFreeBytes: 400,
		Volumes: []Volume{{Device: "C:", TotalBytes: 1000, FreeBytes: 40}},
	}, now)
	if report.SchemaVersion != SchemaVersion { t.Fatalf("schema=%q", report.SchemaVersion) }
	if report.Summary.Critical != 1 || report.Summary.High != 1 {
		t.Fatalf("unexpected severity summary: %+v", report.Summary)
	}
	if report.Findings[0].RuleID != "FIX-DISK-001" || report.Findings[1].RuleID != "FIX-MEM-001" {
		t.Fatalf("unexpected ordered findings: %+v", report.Findings)
	}
	for _, finding := range report.Findings {
		if finding.Repair != "none_read_only_mvp" { t.Fatalf("unexpected repair state: %q", finding.Repair) }
	}
}

func TestAssessDoesNotCallMissingTelemetryHealthy(t *testing.T) {
	report := Assess(Snapshot{CPUCores: 2}, time.Now().UTC())
	if len(report.Findings) != 4 { t.Fatalf("expected four coverage findings, got %d", len(report.Findings)) }
	if report.Findings[0].RuleID != "FIX-COV-001" || report.Findings[1].RuleID != "FIX-COV-002" || report.Findings[2].RuleID != "FIX-COV-004" || report.Findings[3].RuleID != "FIX-COV-005" {
		t.Fatalf("unexpected coverage findings: %+v", report.Findings)
	}
}

func TestAssessFlagsConstrainedDisk(t *testing.T) {
	report := Assess(Snapshot{Volumes: []Volume{{Device: "D:", TotalBytes: 100, FreeBytes: 12}}}, time.Now().UTC())
	if report.Summary.Medium != 1 { t.Fatalf("summary=%+v", report.Summary) }
	if report.Findings[0].RuleID != "FIX-DISK-003" { t.Fatalf("rule=%s", report.Findings[0].RuleID) }
}

func TestAssessRejectsInvalidVolumeMeasurementAsCoverageGap(t *testing.T) {
	report := Assess(Snapshot{Volumes: []Volume{{Device: "X:", TotalBytes: 10, FreeBytes: 11}}}, time.Now().UTC())
	found := false
	for _, finding := range report.Findings { if finding.RuleID == "FIX-COV-003" { found = true } }
	if !found { t.Fatalf("invalid volume coverage finding missing: %+v", report.Findings) }
}

func TestAssessCorrelatesRepeatedWindowsErrors(t *testing.T) {
	now := time.Now().UTC()
	events := []EventRecord{
		{Log:"System", Provider:"Disk", EventID:7, Level:2, TimeCreated:now},
		{Log:"System", Provider:"Disk", EventID:7, Level:2, TimeCreated:now.Add(time.Minute)},
		{Log:"System", Provider:"Disk", EventID:7, Level:2, TimeCreated:now.Add(2*time.Minute)},
		{Log:"Application", Provider:"Other", EventID:1000, Level:2, TimeCreated:now},
	}
	report := Assess(Snapshot{RecentErrors:events}, now)
	found := false
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-REL-001" && finding.Component == "reliability" {
			found = true
			if finding.Severity != "low" { t.Fatalf("severity=%s", finding.Severity) }
		}
	}
	if !found { t.Fatalf("repeated event finding missing: %+v", report.Findings) }
}

func TestAssessRaisesSeverityForFrequentRepeatedErrors(t *testing.T) {
	now := time.Now().UTC()
	events := make([]EventRecord, 5)
	for i := range events {
		events[i] = EventRecord{Log:"System", Provider:"Disk", EventID:7, Level:2, TimeCreated:now.Add(time.Duration(i)*time.Minute)}
	}
	report := Assess(Snapshot{RecentErrors:events}, now)
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-REL-001" && finding.Severity == "medium" { return }
	}
	t.Fatalf("expected medium repeated-error finding: %+v", report.Findings)
}

func TestAssessReportsMissingGatewayAndDNSWithoutRepair(t *testing.T) {
	report := Assess(Snapshot{NetworkAdapters: []NetworkAdapter{{
		Name:"Ethernet", Status:"Up", IPv4:[]string{"192.0.2.10"},
		Gateways:[]string{}, DNSServers:[]string{},
	}}}, time.Now().UTC())
	foundGateway, foundDNS := false, false
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-NET-001" { foundGateway = true }
		if finding.RuleID == "FIX-NET-002" { foundDNS = true }
		if finding.Component == "network" && finding.Repair != "none_read_only_mvp" {
			t.Fatalf("network finding unexpectedly offers repair: %+v", finding)
		}
	}
	if !foundGateway || !foundDNS { t.Fatalf("missing network findings: %+v", report.Findings) }
}

func TestAssessDoesNotTreatDisconnectedAdapterAsConfirmedFault(t *testing.T) {
	report := Assess(Snapshot{NetworkAdapters: []NetworkAdapter{{Name:"Wi-Fi", Status:"Disconnected"}}}, time.Now().UTC())
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-NET-003" && finding.Severity == "informational" { return }
	}
	t.Fatalf("expected informational offline observation: %+v", report.Findings)
}

func TestAssessFlagsStoppedCoreWindowsService(t *testing.T) {
	report := Assess(Snapshot{Services: []ServiceStatus{
		{Name: "RpcSs", State: "Stopped", StartMode: "Auto"},
		{Name: "EventLog", State: "Running", StartMode: "Auto"},
	}}, time.Now().UTC())
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-SVC-001" && finding.Severity == "high" {
			if finding.Repair != "none_read_only_mvp" { t.Fatalf("unexpected repair state: %+v", finding) }
			return
		}
	}
	t.Fatalf("expected high-severity core service finding: %+v", report.Findings)
}

func TestAssessTreatsDefenderStoppedAsInformational(t *testing.T) {
	report := Assess(Snapshot{Services: []ServiceStatus{
		{Name: "WinDefend", State: "Stopped", StartMode: "Manual"},
	}}, time.Now().UTC())
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-SVC-003" {
			if finding.Severity != "informational" { t.Fatalf("unexpected severity: %+v", finding) }
			return
		}
	}
	t.Fatalf("expected Defender service observation: %+v", report.Findings)
}

func TestAssessReportsMissingServiceTelemetry(t *testing.T) {
	report := Assess(Snapshot{Services: []ServiceStatus{}}, time.Now().UTC())
	for _, finding := range report.Findings {
		if finding.RuleID == "FIX-COV-005" { return }
	}
	t.Fatalf("expected service coverage finding: %+v", report.Findings)
}

func TestAssessDoesNotFlagDemandStartedWindowsUpdateService(t *testing.T) {
	report := Assess(Snapshot{Services: []ServiceStatus{
		{Name: "wuauserv", State: "Stopped", StartMode: "Manual"},
	}}, time.Now().UTC())
	for _, finding := range report.Findings {
		if finding.Component == "services" || finding.Component == "security" {
			t.Fatalf("demand-start service should not be flagged: %+v", finding)
		}
	}
}
