// Regression tests for Travel Planning read-only authenticated routes (Apache-2.0).
package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
)

func TestTravelReadOnlyRoutes(t *testing.T) {
	for _, bad := range [][2]string{
		{":18061", "secret"},
		{"0.0.0.0:18061", "secret"},
		{"127.0.0.1:18061", ""},
		{"127.0.0.1:18061", "   "},
	} {
		if travelLocalConfig(bad[0], bad[1]) {
			t.Fatalf("expected invalid config %v to be rejected", bad)
		}
	}
	if !travelLocalConfig("127.0.0.1:18061", "local-token") || !travelLocalConfig("[::1]:18061", "local-token") {
		t.Fatal("expected loopback with token to be accepted")
	}

	app := NewAppServer(&XiaohongshuService{}, "local-token")
	router := setupRoutes(app)

	// Health succeeds without wildcard CORS headers.
	health := httptest.NewRecorder()
	router.ServeHTTP(health, httptest.NewRequest(http.MethodGet, "/health", nil))
	if health.Code != http.StatusOK {
		t.Fatalf("expected /health 200, got %d", health.Code)
	}
	if origin := health.Header().Get("Access-Control-Allow-Origin"); origin != "" {
		t.Fatalf("unexpected CORS header: %q", origin)
	}

	// Upstream write/REST routes are removed.
	for _, route := range [][2]string{
		{http.MethodPost, "/api/v1/publish"},
		{http.MethodPost, "/api/v1/feeds/comment"},
		{http.MethodDelete, "/api/v1/login/cookies"},
		{http.MethodGet, "/api/v1/login/status"},
	} {
		rec := httptest.NewRecorder()
		router.ServeHTTP(rec, httptest.NewRequest(route[0], route[1], nil))
		if rec.Code != http.StatusNotFound {
			t.Fatalf("expected %s %s to be 404, got %d", route[0], route[1], rec.Code)
		}
	}

	// /mcp rejects missing or invalid Bearer tokens.
	listReq := []byte(`{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}`)
	for _, header := range []string{"", "Bearer wrong"} {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/mcp", bytes.NewReader(listReq))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
		if header != "" {
			req.Header.Set("Authorization", header)
		}
		router.ServeHTTP(rec, req)
		if rec.Code != http.StatusUnauthorized {
			t.Fatalf("expected 401 for auth %q, got %d", header, rec.Code)
		}
		if origin := rec.Header().Get("Access-Control-Allow-Origin"); origin != "" {
			t.Fatalf("unexpected CORS header on /mcp: %q", origin)
		}
	}

	// Authenticated tools/list exposes only the three read-only tools.
	rec := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodPost, "/mcp", bytes.NewReader(listReq))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	req.Header.Set("Authorization", "Bearer local-token")
	router.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("expected authenticated tools/list 200, got %d: %s", rec.Code, rec.Body.String())
	}
	var payload struct {
		Result struct {
			Tools []struct {
				Name string `json:"name"`
			} `json:"tools"`
		} `json:"result"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &payload); err != nil {
		t.Fatalf("failed to decode tools/list response: %v", err)
	}
	names := make([]string, 0, len(payload.Result.Tools))
	for _, tool := range payload.Result.Tools {
		names = append(names, tool.Name)
	}
	slices.Sort(names)
	want := []string{"check_login_status", "get_feed_detail", "search_feeds"}
	if !slices.Equal(names, want) {
		t.Fatalf("expected tools %v, got %v", want, names)
	}
}
