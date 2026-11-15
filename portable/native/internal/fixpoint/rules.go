package fixpoint

import (
	"fmt"
	"sort"
	"strings"
	"time"
)

func Assess(snapshot Snapshot, now time.Time) Report {
	if now.IsZero() {
		now = time.Now().UTC()
	}
	findings := make([]Finding, 0)
	observed := snapshot.CollectedAt
	if observed.IsZero() {
		observed = now
	}
	add := func(rule, severity, component, title, detail, evidence, recommendation, confidence string) {
		findings = append(findings, Finding{
			RuleID: rule, Severity: severity, Component: component, Title: title,
			Detail: detail, Evidence: evidence, Recommendation: recommendation,
			Confidence: confidence, ObservedAt: observed, Repair: "none_read_only_mvp",
		})
	}

	if snapshot.CPUCores > 0 && snapshot.CPUCores < 2 {
		add("FIX-SYS-001", "low", "processor", "Single logical processor",
			"The operating system reports fewer than two logical processors. This may limit multitasking but is not by itself proof of a fault.",
			fmt.Sprintf("logical_processors=%d", snapshot.CPUCores),
			"Review workload requirements and the device specification before considering hardware changes.", "high")
	}
	if snapshot.MemoryTotalBytes > 0 && snapshot.MemoryFreeBytes <= snapshot.MemoryTotalBytes {
		freePct := float64(snapshot.MemoryFreeBytes) / float64(snapshot.MemoryTotalBytes) * 100
		if freePct < 5 {
			add("FIX-MEM-001", "high", "memory", "Critically low available memory",
				"Available physical memory is below 5% of the reported total. This can contribute to paging and application instability.",
				fmt.Sprintf("available_bytes=%d total_bytes=%d available_percent=%.2f", snapshot.MemoryFreeBytes, snapshot.MemoryTotalBytes, freePct),
				"Identify memory-heavy applications using the operating system's task monitor. Do not terminate processes automatically.", "high")
		} else if freePct < 10 {
			add("FIX-MEM-002", "medium", "memory", "Low available memory",
				"Available physical memory is below 10% of the reported total.",
				fmt.Sprintf("available_bytes=%d total_bytes=%d available_percent=%.2f", snapshot.MemoryFreeBytes, snapshot.MemoryTotalBytes, freePct),
				"Review active workload and memory use; repeat the measurement after closing user-approved applications.", "high")
		}
	} else {
		add("FIX-COV-001", "informational", "memory", "Memory telemetry unavailable",
			"The collector did not return a valid total and available physical-memory pair. No memory-pressure conclusion was made.",
			"memory_total_bytes_or_free_bytes_missing", "Run with the required local permissions or use a supported collector.", "high")
	}

	if len(snapshot.Volumes) == 0 {
		add("FIX-COV-002", "informational", "storage", "Storage telemetry unavailable",
			"No supported local volume data was returned. Storage health has not been assessed.",
			"volume_count=0", "Check platform support and local permissions, then repeat the scan.", "high")
	}
	for _, volume := range snapshot.Volumes {
		if volume.TotalBytes == 0 || volume.FreeBytes > volume.TotalBytes {
			add("FIX-COV-003", "informational", "storage", "Invalid volume measurement",
				"A volume returned inconsistent capacity values and was excluded from capacity assessment.",
				fmt.Sprintf("device=%s total_bytes=%d free_bytes=%d", volume.Device, volume.TotalBytes, volume.FreeBytes),
				"Check the operating-system volume report; no repair is recommended from this measurement.", "high")
			continue
		}
		freePct := float64(volume.FreeBytes) / float64(volume.TotalBytes) * 100
		evidence := fmt.Sprintf("device=%s free_bytes=%d total_bytes=%d free_percent=%.2f", volume.Device, volume.FreeBytes, volume.TotalBytes, freePct)
		if freePct < 5 {
			add("FIX-DISK-001", "critical", "storage", "Critically low free storage",
				"The volume has less than 5% free capacity. This can prevent updates, temporary-file creation and normal application operation.",
				evidence, "Review large files and application caches with the device owner. Back up important data before any cleanup.", "high")
		} else if freePct < 10 {
			add("FIX-DISK-002", "high", "storage", "Low free storage",
				"The volume has less than 10% free capacity.",
				evidence, "Review storage usage and plan an owner-approved cleanup or capacity expansion.", "high")
		} else if freePct < 15 {
			add("FIX-DISK-003", "medium", "storage", "Storage capacity is becoming constrained",
				"The volume has less than 15% free capacity.",
				evidence, "Monitor growth and review removable or backed-up data before capacity becomes critical.", "high")
		}
	}

	// Network configuration is observational only. A disconnected interface may be
	// intentional, so connectivity gaps are informational rather than repair triggers.
	if len(snapshot.NetworkAdapters) == 0 {
		add("FIX-COV-004", "informational", "network", "Network adapter telemetry unavailable",
			"No physical network adapter configuration was returned. Network connectivity has not been assessed.",
			"physical_adapter_count=0", "Check Windows network-management cmdlet availability and repeat the scan.", "high")
	} else {
		active := 0
		for _, adapter := range snapshot.NetworkAdapters {
			if !strings.EqualFold(adapter.Status, "Up") { continue }
			active++
			if len(adapter.Gateways) == 0 {
				add("FIX-NET-001", "informational", "network", "Active adapter has no IPv4 default gateway",
					"The adapter reports Up but no IPv4 default gateway was returned. This may be expected on an isolated or specialized network.",
					fmt.Sprintf("adapter=%s status=%s ipv4_count=%d gateway_count=0", adapter.Name, adapter.Status, len(adapter.IPv4)),
					"Confirm the intended network topology and DHCP/static configuration with the device owner.", "high")
			}
			if len(adapter.DNSServers) == 0 {
				add("FIX-NET-002", "informational", "network", "Active adapter has no IPv4 DNS server",
					"The adapter reports Up but no IPv4 DNS server was returned. Name resolution may depend on another interface or a non-IPv4 configuration.",
					fmt.Sprintf("adapter=%s status=%s dns_server_count=0", adapter.Name, adapter.Status),
					"Review the approved DNS configuration; do not overwrite DNS settings automatically.", "high")
			}
		}
		if active == 0 {
			add("FIX-NET-003", "informational", "network", "No physical network adapter reports Up",
				"None of the enumerated physical network adapters reports an Up state. The device may intentionally be offline or disconnected.",
				fmt.Sprintf("physical_adapter_count=%d", len(snapshot.NetworkAdapters)),
				"Check cabling, Wi-Fi state and the user's intended connectivity before changing any adapter settings.", "high")
		}
	}


	// Service state is evidence only. FixPoint never starts, stops, enables or
	// reconfigures services. Some Windows services are demand-started by design.
	if len(snapshot.Services) == 0 {
		add("FIX-COV-005", "informational", "services", "Windows service telemetry unavailable",
			"No allowlisted Windows service state was returned. Service health has not been assessed.",
			"service_count=0", "Check Windows CIM service inventory availability and repeat the scan.", "high")
	} else {
		for _, service := range snapshot.Services {
			name := strings.TrimSpace(service.Name)
			state := strings.TrimSpace(service.State)
			startMode := strings.TrimSpace(service.StartMode)
			evidence := fmt.Sprintf("service=%s state=%s start_mode=%s", name, state, startMode)
			switch strings.ToLower(name) {
			case "rpcss", "eventlog":
				if !strings.EqualFold(state, "Running") || strings.EqualFold(startMode, "Disabled") {
					add("FIX-SVC-001", "high", "services", "Core Windows service is not running",
						"A core Windows service required by normal operating-system operation is not reported as Running or is configured as Disabled. Confirm the service state and recent system events before taking action.",
						evidence, "Escalate for technician review. Do not change the service startup mode or state without a separate approved recovery procedure.", "high")
				}
			case "bfe":
				if !strings.EqualFold(state, "Running") || strings.EqualFold(startMode, "Disabled") {
					add("FIX-SVC-002", "medium", "security", "Base Filtering Engine is not running",
						"The Windows Base Filtering Engine is not reported as Running. This can affect Windows Firewall and IPsec policy enforcement; managed-device policy or platform configuration may explain the state.",
						evidence, "Verify the organisation's security policy and Windows Firewall configuration with the device owner. Do not enable or restart the service automatically.", "medium")
				}
			case "windefend":
				if !strings.EqualFold(state, "Running") || strings.EqualFold(startMode, "Disabled") {
					add("FIX-SVC-003", "informational", "security", "Microsoft Defender service is not running",
						"Microsoft Defender Antivirus service is not reported as Running. A third-party antivirus product, passive mode or organisation policy may explain this observation; this is not proof that the device is unprotected.",
						evidence, "Verify the active endpoint-protection product and its health in the organisation's approved security console.", "low")
				}
			}
		}
	}

	// Correlate repeated event IDs by log/provider within the sampled 24-hour window.
	// Event messages are deliberately not collected because they may contain user data.
	eventGroups := map[string][]EventRecord{}
	for _, event := range snapshot.RecentErrors {
		key := fmt.Sprintf("%s|%s|%d", event.Log, event.Provider, event.EventID)
		eventGroups[key] = append(eventGroups[key], event)
	}
	for _, events := range eventGroups {
		if len(events) < 3 { continue }
		severity := "low"
		if len(events) >= 5 { severity = "medium" }
		first := events[0]
		add("FIX-REL-001", severity, "reliability", "Repeated Windows event errors",
			"The same Windows event source and event ID appeared at least three times in the bounded recent-error sample. This is a correlation signal, not a diagnosis of root cause.",
			fmt.Sprintf("log=%s provider=%s event_id=%d sampled_occurrences=%d sample_window=24h", first.Log, first.Provider, first.EventID, len(events)),
			"Review the matching event entries and correlate their timestamps with the user's reported symptoms before selecting a repair.", "medium")
	}

	sort.Slice(findings, func(i, j int) bool {
		rank := map[string]int{"critical": 0, "high": 1, "medium": 2, "low": 3, "informational": 4}
		if rank[findings[i].Severity] != rank[findings[j].Severity] {
			return rank[findings[i].Severity] < rank[findings[j].Severity]
		}
		if findings[i].RuleID != findings[j].RuleID { return findings[i].RuleID < findings[j].RuleID }
		return findings[i].Evidence < findings[j].Evidence
	})
	summary := Summary{Findings: len(findings)}
	for _, finding := range findings {
		switch finding.Severity {
		case "critical": summary.Critical++
		case "high": summary.High++
		case "medium": summary.Medium++
		case "low": summary.Low++
		}
	}
	return Report{
		SchemaVersion: SchemaVersion, Product: "FixPoint Field", GeneratedAt: now.UTC(),
		Snapshot: snapshot, Summary: summary, Findings: findings,
		Boundaries: []string{
			"Deterministic local rules only; no AI model or Ollama runtime is used.",
			"This MVP performs read-only inspection and does not repair, delete, disable, install or modify anything.",
			"Low disk capacity and memory pressure are indicators, not proof of a hardware defect.",
			"Storage capacity data is not SMART health and does not establish physical disk condition.",
			"Unavailable telemetry is reported as a coverage gap, not interpreted as a healthy result.",
			"Recent event-log inspection samples at most 20 critical/error events per supported log and excludes event message text.",
			"Network adapter findings are informational configuration observations; no external connectivity probes or network changes are performed.",
			"Windows service checks inspect a fixed allowlist and never change service state or startup configuration.",
		},
	}
}
