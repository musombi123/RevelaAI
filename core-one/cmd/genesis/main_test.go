package main

import (
	"strings"
	"testing"
)

func TestRemoteGenesisListenerRequiresGatewayCredential(t *testing.T) {
	t.Setenv("GENESIS_ADMIN_TOKEN", "")
	t.Setenv("REVELAAI_CORE_SERVICE_TOKEN", "")
	t.Setenv("GENESIS_TRUST_PROXY_TLS", "true")

	err := validateServerConfiguration("0.0.0.0:10000", "", "")
	if err == nil || !strings.Contains(err.Error(), "REVELAAI_CORE_SERVICE_TOKEN") {
		t.Fatalf("expected missing gateway credential error, got %v", err)
	}

	t.Setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-gateway-token")
	if err := validateServerConfiguration("0.0.0.0:10000", "", ""); err != nil {
		t.Fatalf("shared gateway credential should authorize the remote listener: %v", err)
	}
}
