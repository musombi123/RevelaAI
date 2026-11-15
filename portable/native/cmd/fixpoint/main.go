// Command fixpoint is the deterministic, model-free FixPoint diagnostic entry point.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"time"

	"github.com/musombi123/revela-field-engine/internal/fixpoint"
	"github.com/musombi123/revela-field-engine/internal/guardian"
)

func main() {
	if len(os.Args) < 2 || os.Args[1] != "scan" {
		fmt.Fprintln(os.Stderr, "FixPoint Field — Diagnose with evidence. Repair with control.")
		fmt.Fprintln(os.Stderr, "Usage: fixpoint scan --authorized [--out report.json]")
		os.Exit(2)
	}
	fs := flag.NewFlagSet("scan", flag.ExitOnError)
	outPath := fs.String("out", "", "optional new JSON report path; existing files are never overwritten")
	authorized := fs.Bool("authorized", false, "confirm you own or are authorised to inspect this computer")
	if err := fs.Parse(os.Args[2:]); err != nil { fail(err) }
	decision := guardian.Evaluate(guardian.Request{Action: "system_inventory", Scope: "local", Authorized: *authorized})
	if !decision.Allowed { fail(fmt.Errorf("Guardian denied FixPoint scan: %s", decision.Reason)) }
	snapshot, err := fixpoint.Collect()
	if err != nil { fail(err) }
	report := fixpoint.Assess(snapshot, time.Now().UTC())
	encoder := json.NewEncoder(os.Stdout)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(report); err != nil { fail(err) }
	if *outPath != "" {
		data, err := json.MarshalIndent(report, "", "  ")
		if err != nil { fail(err) }
		file, err := os.OpenFile(*outPath, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil { fail(fmt.Errorf("create new report without overwriting an existing file: %w", err)) }
		if _, err := file.Write(append(data, '\n')); err != nil { _ = file.Close(); fail(err) }
		if err := file.Close(); err != nil { fail(err) }
	}
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "FixPoint:", err)
	os.Exit(1)
}
