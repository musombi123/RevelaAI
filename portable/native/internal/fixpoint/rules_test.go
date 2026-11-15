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
	if len(report.Findings) != 2 { t.Fatalf("expected two coverage findings, got %d", len(report.Findings)) }
	if report.Findings[0].RuleID != "FIX-COV-001" || report.Findings[1].RuleID != "FIX-COV-002" {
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
