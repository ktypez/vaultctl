package gw

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

// newTestClient points a client at a handler with an explicit identity token.
func newTestClient(t *testing.T, h http.HandlerFunc) *Client {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	return &Client{Base: srv.URL, Token: "vct_test", http: srv.Client()}
}

// identityHandler rejects a missing/foreign bearer and echoes the routes.
func identityHandler(t *testing.T, body map[string]any) http.HandlerFunc {
	t.Helper()
	return func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer vct_test" {
			w.WriteHeader(http.StatusUnauthorized)
			json.NewEncoder(w).Encode(map[string]any{"error": "unauthorized"})
			return
		}
		json.NewEncoder(w).Encode(body)
	}
}

func TestHealthNeedsNoIdentity(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "" {
			t.Errorf("health must not send an identity, got %q", r.Header.Get("Authorization"))
		}
		json.NewEncoder(w).Encode(map[string]any{"ok": true, "store_unlocked": true})
	}))
	t.Cleanup(srv.Close)
	c := &Client{Base: srv.URL, http: srv.Client()}

	h, err := c.Health()
	if err != nil {
		t.Fatalf("Health: %v", err)
	}
	if !h.OK || !h.StoreUnlocked {
		t.Fatalf("unexpected health: %+v", h)
	}
}

func TestWhoamiSendsBearer(t *testing.T) {
	c := newTestClient(t, identityHandler(t, map[string]any{
		"principal": "t3-agent", "kind": "agent", "tier": "agent",
	}))
	w, err := c.Whoami()
	if err != nil {
		t.Fatalf("Whoami: %v", err)
	}
	if w.Principal != "t3-agent" || w.Kind != "agent" || w.Tier != "agent" {
		t.Fatalf("unexpected whoami: %+v", w)
	}
}

func TestWhoamiWithoutIdentityFailsLocally(t *testing.T) {
	called := false
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		called = true
	}))
	t.Cleanup(srv.Close)
	c := &Client{Base: srv.URL, http: srv.Client()}

	if _, err := c.Whoami(); err != ErrNoIdentity {
		t.Fatalf("want ErrNoIdentity, got %v", err)
	}
	if called {
		t.Fatal("a request was sent without an identity")
	}
}

func TestMint(t *testing.T) {
	c := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/mint" {
			t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
		}
		var in map[string]string
		json.NewDecoder(r.Body).Decode(&in)
		if in["entry"] != "OPENROUTER_KEY" {
			t.Errorf("entry = %q", in["entry"])
		}
		uses := 1
		json.NewEncoder(w).Encode(map[string]any{
			"placeholder": "vlt_abc", "entry": "OPENROUTER_KEY",
			"host": "openrouter.ai", "expires_at": 1700000000,
			"uses_left": &uses, "needs_approval": true,
		})
	})
	m, err := c.Mint("OPENROUTER_KEY")
	if err != nil {
		t.Fatalf("Mint: %v", err)
	}
	if m.Placeholder != "vlt_abc" || m.Entry != "OPENROUTER_KEY" ||
		m.Host != "openrouter.ai" || !m.NeedsApproval {
		t.Fatalf("unexpected mint: %+v", m)
	}
	if m.UsesLeft == nil || *m.UsesLeft != 1 {
		t.Fatalf("uses_left = %v", m.UsesLeft)
	}
}

func TestAPIErrorCarriesServerMessage(t *testing.T) {
	c := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusForbidden)
		json.NewEncoder(w).Encode(map[string]any{"error": "insufficient tier"})
	})
	_, err := c.Mint("SECRET")
	var apiErr APIError
	if err == nil {
		t.Fatal("want an error")
	}
	if e, ok := err.(APIError); ok {
		apiErr = e
	} else {
		t.Fatalf("want APIError, got %T: %v", err, err)
	}
	if apiErr.Code != 403 || apiErr.Message != "insufficient tier" {
		t.Fatalf("unexpected APIError: %+v", apiErr)
	}
}

func TestPendingApproveDeny(t *testing.T) {
	var approved, denied string
	c := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/pending":
			json.NewEncoder(w).Encode(map[string]any{
				"pending": []map[string]any{{
					"id": "ab12", "principal_id": "t3-agent",
					"entry_name": "OPENROUTER_KEY", "method": "POST",
					"host": "openrouter.ai", "path": "/v1/chat",
				}},
			})
		case "/approve":
			approved = decodeID(r)
			json.NewEncoder(w).Encode(map[string]any{"id": approved, "decision": "allow"})
		case "/deny":
			denied = decodeID(r)
			json.NewEncoder(w).Encode(map[string]any{"id": denied, "decision": "deny"})
		}
	})

	rows, err := c.Pending()
	if err != nil || len(rows) != 1 || rows[0].EntryName != "OPENROUTER_KEY" {
		t.Fatalf("Pending = %+v, %v", rows, err)
	}
	if err := c.Approve("ab12"); err != nil {
		t.Fatalf("Approve: %v", err)
	}
	if err := c.Deny("cd34"); err != nil {
		t.Fatalf("Deny: %v", err)
	}
	if approved != "ab12" || denied != "cd34" {
		t.Fatalf("approve/deny ids = %q/%q", approved, denied)
	}
}

func TestPrincipalsAndRevoke(t *testing.T) {
	var revoked string
	c := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/principals":
			json.NewEncoder(w).Encode(map[string]any{
				"principals": []map[string]any{{
					"id": "t3-agent", "kind": "agent", "tier": "agent",
					"active": true,
				}},
			})
		case "/revoke":
			revoked = decodeName(r)
			json.NewEncoder(w).Encode(map[string]any{"principal": revoked, "revoked": true})
		}
	})
	ps, err := c.Principals()
	if err != nil || len(ps) != 1 || ps[0].ID != "t3-agent" || !ps[0].Active {
		t.Fatalf("Principals = %+v, %v", ps, err)
	}
	if err := c.Revoke("t3-agent"); err != nil {
		t.Fatalf("Revoke: %v", err)
	}
	if revoked != "t3-agent" {
		t.Fatalf("revoked = %q", revoked)
	}
}

func TestResolveIdentityPrecedence(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "id")
	if err := os.WriteFile(path, []byte("vct_from_file\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	// Inline wins over everything.
	if got, _ := ResolveIdentity("vct_inline", path); got != "vct_inline" {
		t.Fatalf("inline = %q", got)
	}
	// A file is read and trimmed.
	if got, err := ResolveIdentity("", path); err != nil || got != "vct_from_file" {
		t.Fatalf("file = %q, %v", got, err)
	}
	// $VAULT_IDENTITY_FILE is the fallback file.
	t.Setenv(IdentityFileEnv, path)
	if got, err := ResolveIdentity("", ""); err != nil || got != "vct_from_file" {
		t.Fatalf("env file = %q, %v", got, err)
	}
	// $VAULT_IDENTITY is last.
	t.Setenv(IdentityFileEnv, "")
	t.Setenv(IdentityEnv, "vct_env")
	if got, err := ResolveIdentity("", ""); err != nil || got != "vct_env" {
		t.Fatalf("env = %q, %v", got, err)
	}
	// Nothing at all.
	t.Setenv(IdentityEnv, "")
	if _, err := ResolveIdentity("", ""); err != ErrNoIdentity {
		t.Fatalf("want ErrNoIdentity, got %v", err)
	}
}

func decodeID(r *http.Request) string   { return decodeField(r, "id") }
func decodeName(r *http.Request) string { return decodeField(r, "name") }

func decodeField(r *http.Request, key string) string {
	var m map[string]string
	json.NewDecoder(r.Body).Decode(&m)
	return m[key]
}
