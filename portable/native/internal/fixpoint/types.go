// Package fixpoint provides deterministic, evidence-labelled diagnostics.
// It has no model, network, database, or automatic-repair dependency.
package fixpoint

import "time"

const SchemaVersion = "fixpoint.report.v1"

type Volume struct {
	Device     string  `json:"device"`
	Filesystem string  `json:"filesystem,omitempty"`
	TotalBytes uint64  `json:"total_bytes"`
	FreeBytes  uint64  `json:"free_bytes"`
}

type NetworkAdapter struct {
	Name string `json:"name"`
	Description string `json:"description,omitempty"`
	Status string `json:"status"`
	IPv4 []string `json:"ipv4"`
	Gateways []string `json:"gateways"`
	DNSServers []string `json:"dns_servers"`
}

type EventRecord struct {
	Log string `json:"log"`
	Provider string `json:"provider"`
	EventID uint16 `json:"event_id"`
	Level uint8 `json:"level"`
	TimeCreated time.Time `json:"time_created"`
}

type ServiceStatus struct {
	Name string `json:"name"`
	State string `json:"state"`
	StartMode string `json:"start_mode"`
}

type Snapshot struct {
	CollectedAt       time.Time `json:"collected_at"`
	Hostname          string    `json:"hostname"`
	OS                string    `json:"os"`
	OSVersion         string    `json:"os_version,omitempty"`
	Architecture      string    `json:"architecture"`
	CPUCores          int       `json:"cpu_cores"`
	MemoryTotalBytes  uint64    `json:"memory_total_bytes,omitempty"`
	MemoryFreeBytes   uint64    `json:"memory_free_bytes,omitempty"`
	Volumes           []Volume  `json:"volumes"`
	RecentErrors      []EventRecord `json:"recent_errors"`
	NetworkAdapters   []NetworkAdapter `json:"network_adapters"`
	Services          []ServiceStatus `json:"services"`
	Warnings          []string  `json:"warnings"`
}

type Finding struct {
	RuleID         string    `json:"rule_id"`
	Severity       string    `json:"severity"`
	Component      string    `json:"component"`
	Title          string    `json:"title"`
	Detail         string    `json:"detail"`
	Evidence       string    `json:"evidence"`
	Recommendation string    `json:"recommendation"`
	Confidence     string    `json:"confidence"`
	ObservedAt     time.Time `json:"observed_at"`
	Repair         string    `json:"repair"`
}

type Report struct {
	SchemaVersion string    `json:"schema_version"`
	Product       string    `json:"product"`
	GeneratedAt   time.Time `json:"generated_at"`
	Snapshot      Snapshot  `json:"snapshot"`
	Summary       Summary   `json:"summary"`
	Findings      []Finding `json:"findings"`
	Boundaries    []string  `json:"boundaries"`
}

type Summary struct {
	Findings int `json:"findings"`
	Critical int `json:"critical"`
	High     int `json:"high"`
	Medium   int `json:"medium"`
	Low      int `json:"low"`
}

