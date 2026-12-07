// Package gw is a client for the vaultgw admin/control API (docs/gateway.md
// §4.2). It authenticates with a vct_… identity token over loopback and never
// returns a secret value — only placeholders, metadata and decisions.
package gw

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"
)

const (
	defaultURL = "http://127.0.0.1:8790"

	// URLEnv overrides the admin base URL.
	URLEnv = "VAULT_GW_URL"
	// IdentityEnv carries the vct_… identity token inline (prefer the file).
	IdentityEnv = "VAULT_IDENTITY"
	// IdentityFileEnv points at a 0600 file holding the identity token.
	IdentityFileEnv = "VAULT_IDENTITY_FILE"
	// TokenPrefix is the identity token prefix.
	TokenPrefix = "vct_"
)

// ErrNoIdentity means no identity token was available.
var ErrNoIdentity = errors.New(
	"no identity: set VAULT_IDENTITY or VAULT_IDENTITY_FILE, or pass --identity-file")

// APIError carries an HTTP status and the server's error message.
type APIError struct {
	Code    int
	Message string
}

func (e APIError) Error() string {
	if e.Message != "" {
		return fmt.Sprintf("%s (HTTP %d)", e.Message, e.Code)
	}
	return fmt.Sprintf("HTTP %d", e.Code)
}

// Client is a gateway admin client. A zero Token is allowed for the public
// routes (/health); every authenticated route fails locally with
// ErrNoIdentity before a request is made.
type Client struct {
	Base  string
	Token string
	http  *http.Client
}

// New builds a client. The identity is resolved from the arguments first, then
// the environment ($VAULT_IDENTITY_FILE, then $VAULT_IDENTITY).
func New(inline, identityFile string) *Client {
	base := os.Getenv(URLEnv)
	if base == "" {
		base = defaultURL
	}
	tok, _ := ResolveIdentity(inline, identityFile)
	return &Client{
		Base:  strings.TrimSuffix(base, "/"),
		Token: tok,
		http: &http.Client{
			Timeout: 10 * time.Second,
			// Bypass any system proxy: the admin API is loopback-only.
			Transport: &http.Transport{Proxy: nil},
		},
	}
}

// ResolveIdentity finds an identity token: an inline value, then a file (an
// explicit path or $VAULT_IDENTITY_FILE), then $VAULT_IDENTITY.
func ResolveIdentity(inline, identityFile string) (string, error) {
	if t := strings.TrimSpace(inline); t != "" {
		return t, nil
	}
	file := identityFile
	if file == "" {
		file = os.Getenv(IdentityFileEnv)
	}
	if file != "" {
		b, err := os.ReadFile(file)
		if err != nil {
			return "", fmt.Errorf("cannot read identity file: %w", err)
		}
		if t := strings.TrimSpace(string(b)); t != "" {
			return t, nil
		}
		return "", ErrNoIdentity
	}
	if t := strings.TrimSpace(os.Getenv(IdentityEnv)); t != "" {
		return t, nil
	}
	return "", ErrNoIdentity
}

// RequireIdentity returns ErrNoIdentity when no token is configured.
func (c *Client) RequireIdentity() error {
	if c.Token == "" {
		return ErrNoIdentity
	}
	return nil
}

// URL is the admin base URL, for display (e.g. the dashboard header).
func (c *Client) URL() string { return c.Base }

// do performs one request; auth adds (and requires) the bearer identity.
func (c *Client) do(method, path string, body any, auth bool) (int, []byte, error) {
	if auth {
		if err := c.RequireIdentity(); err != nil {
			return 0, nil, err
		}
	}
	var rdr io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return 0, nil, err
		}
		rdr = bytes.NewReader(raw)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, method, c.Base+path, rdr)
	if err != nil {
		return 0, nil, err
	}
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if c.Token != "" {
		req.Header.Set("Authorization", "Bearer "+c.Token)
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return 0, nil, fmt.Errorf("cannot reach gateway at %s: %w", c.Base, err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)

	if resp.StatusCode >= 400 {
		return resp.StatusCode, raw, APIError{
			Code:    resp.StatusCode,
			Message: serverError(raw),
		}
	}
	return resp.StatusCode, raw, nil
}

// serverError pulls the server's JSON error field, falling back to raw text.
func serverError(raw []byte) string {
	var m map[string]any
	if json.Unmarshal(raw, &m) == nil {
		if s, ok := m["error"].(string); ok && s != "" {
			return s
		}
	}
	return strings.TrimSpace(string(raw))
}

func decode(raw []byte, v any) error {
	if len(bytes.TrimSpace(raw)) == 0 {
		return nil
	}
	return json.Unmarshal(raw, v)
}

// Health is GET /health (public).
type Health struct {
	OK            bool `json:"ok"`
	StoreUnlocked bool `json:"store_unlocked"`
}

// Whoami is GET /whoami.
type Whoami struct {
	Principal string `json:"principal"`
	Kind      string `json:"kind"`
	Tier      string `json:"tier"`
}

// Mint is the result of POST /mint.
type Mint struct {
	Placeholder   string `json:"placeholder"`
	Entry         string `json:"entry"`
	Host          string `json:"host"`
	ExpiresAt     int64  `json:"expires_at"`
	UsesLeft      *int   `json:"uses_left"`
	NeedsApproval bool   `json:"needs_approval"`
}

// Pending is one held request awaiting a human decision.
type Pending struct {
	ID          string `json:"id"`
	PrincipalID string `json:"principal_id"`
	EntryName   string `json:"entry_name"`
	Method      string `json:"method"`
	Host        string `json:"host"`
	Path        string `json:"path"`
	CreatedAt   int64  `json:"created_at"`
	ExpiresAt   int64  `json:"expires_at"`
}

// Principal is a redacted principal row (never the token hash).
type Principal struct {
	ID        string `json:"id"`
	Kind      string `json:"kind"`
	Tier      string `json:"tier"`
	ExpiresAt *int64 `json:"expires_at"`
	RevokedAt *int64 `json:"revoked_at"`
	CreatedAt int64  `json:"created_at"`
	Active    bool   `json:"active"`
}

// Health queries the gateway (no identity needed).
func (c *Client) Health() (Health, error) {
	var h Health
	_, raw, err := c.do("GET", "/health", nil, false)
	if err != nil {
		return h, err
	}
	return h, decode(raw, &h)
}

// Whoami identifies the caller.
func (c *Client) Whoami() (Whoami, error) {
	var w Whoami
	_, raw, err := c.do("GET", "/whoami", nil, true)
	if err != nil {
		return w, err
	}
	return w, decode(raw, &w)
}

// Mint asks for a capability placeholder bound to (caller, entry).
func (c *Client) Mint(entry string) (Mint, error) {
	var m Mint
	_, raw, err := c.do("POST", "/mint", map[string]string{"entry": entry}, true)
	if err != nil {
		return m, err
	}
	return m, decode(raw, &m)
}

// Pending lists held requests awaiting approval (trusted identity only).
func (c *Client) Pending() ([]Pending, error) {
	_, raw, err := c.do("GET", "/pending", nil, true)
	if err != nil {
		return nil, err
	}
	var env struct {
		Pending []Pending `json:"pending"`
	}
	if err := decode(raw, &env); err != nil {
		return nil, err
	}
	return env.Pending, nil
}

// Approve allows a held request (trusted identity only).
func (c *Client) Approve(id string) error {
	_, _, err := c.do("POST", "/approve", map[string]string{"id": id}, true)
	return err
}

// Deny rejects a held request (trusted identity only).
func (c *Client) Deny(id string) error {
	_, _, err := c.do("POST", "/deny", map[string]string{"id": id}, true)
	return err
}

// Principals lists principals, redacted (trusted identity only).
func (c *Client) Principals() ([]Principal, error) {
	_, raw, err := c.do("GET", "/principals", nil, true)
	if err != nil {
		return nil, err
	}
	var env struct {
		Principals []Principal `json:"principals"`
	}
	if err := decode(raw, &env); err != nil {
		return nil, err
	}
	return env.Principals, nil
}

// Revoke revokes a principal and purges its capabilities (trusted only).
func (c *Client) Revoke(name string) error {
	_, _, err := c.do("POST", "/revoke", map[string]string{"name": name}, true)
	return err
}
