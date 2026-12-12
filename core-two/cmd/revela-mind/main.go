package main

import (
	"context"
	"crypto/sha256"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"revela-mind.local/core-two/mind"
)

func main() {
	if err := verifyOwnerRecipe(); err != nil {
		log.Fatal(err)
	}
	repoRoot := flag.String("repo-root", "..", "repository root containing core-zero, core-one, and core-two")
	listen := flag.String("listen", "127.0.0.1:8782", "Mind HTTP listener; loopback is the safe default")
	daemon := flag.Bool("daemon", false, "run the 24-hour Mirror → Mutator → Judge cycle")
	once := flag.Bool("once", false, "run one Mirror → Mutator → Judge cycle and exit")
	interval := flag.Duration("interval", 24*time.Hour, "daemon cycle interval; default 24h")
	flag.Parse()

	root, err := filepath.Abs(*repoRoot)
	if err != nil { log.Fatal(err) }
	host, _, splitErr := net.SplitHostPort(*listen)
	if splitErr != nil { log.Fatalf("invalid listen address %q: %v", *listen, splitErr) }
	loopback := strings.EqualFold(host, "localhost")
	if ip, parseErr := netip.ParseAddr(strings.Trim(host, "[]")); parseErr == nil && ip.IsLoopback() { loopback = true }
	if !loopback && strings.TrimSpace(os.Getenv("REVELAAI_CORE_SERVICE_TOKEN")) == "" {
		log.Fatal("refusing a non-loopback listener without REVELAAI_CORE_SERVICE_TOKEN; set a long random secret or bind to 127.0.0.1")
	}
	service, err := mind.NewService(root)
	if err != nil { log.Fatal(err) }
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if *once {
		if err := service.RunOnce(ctx); err != nil {
			log.Fatalf("Mind daily cycle failed: %v", err)
		}
		fmt.Fprintln(os.Stderr, "Mind daily cycle completed.")
		return
	}
	if *daemon { go service.RunDaemon(ctx, *interval) }
	server := &http.Server{Addr:*listen, Handler:service.WithTelemetry(service), ReadHeaderTimeout:5*time.Second, ReadTimeout:30*time.Second, WriteTimeout:0, IdleTimeout:60*time.Second, MaxHeaderBytes:1<<20}
	go func(){ <-ctx.Done(); shutdown,cancel:=context.WithTimeout(context.Background(),8*time.Second); defer cancel(); _=server.Shutdown(shutdown) }()
	fmt.Fprintf(os.Stderr,"USECT-TWO %s listening on %s; model_free=true; daemon=%t; auto_merge=false\n",mind.Version,*listen,*daemon)
	fmt.Fprintln(os.Stderr,"Evolutions are review-only. Only the RevelaAI gateway is authorized for remote API access; keep public exposure behind TLS and rate limits.")
	if err:=server.ListenAndServe();err!=nil&&err!=http.ErrServerClosed{log.Fatal(err)}
}


func verifyOwnerRecipe() error {
    mode := strings.ToLower(strings.TrimSpace(os.Getenv("REVELA_UNCOPYABLE_ENFORCE")))
    if mode != "1" && mode != "true" && mode != "yes" && mode != "on" {
        return nil
    }
    path := strings.TrimSpace(os.Getenv("REVELA_MASTER_KEY_PATH"))
    if path == "" {
        home, err := os.UserHomeDir()
        if err != nil {
            return fmt.Errorf("Need RevelaCode Brain - Contact founder: owner home is unavailable")
        }
        path = filepath.Join(home, ".revela_recipe", "master.key")
    }
    key, err := os.ReadFile(path)
    if err != nil {
        return fmt.Errorf("Need RevelaCode Brain - Contact founder: owner recipe is unavailable")
    }
    if len(key) != 512 {
        return fmt.Errorf("Need RevelaCode Brain - Contact founder: owner recipe length is invalid")
    }
    expected := strings.TrimSpace(os.Getenv("REVELA_RECIPE_EXPECTED_SHA256"))
    if expected != "" {
        digest := sha256.Sum256(key)
        if !strings.EqualFold(fmt.Sprintf("%x", digest), expected) {
            return fmt.Errorf("Need RevelaCode Brain - Contact founder: owner recipe fingerprint mismatch")
        }
    }
    return nil
}
