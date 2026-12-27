// Regression tests for the local search-wait repair (Apache-2.0).
package xiaohongshu

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/go-rod/rod"
	"github.com/go-rod/rod/lib/launcher"
	"github.com/go-rod/rod/lib/proto"
)

func TestSearchReadiness(t *testing.T) {
	bin := os.Getenv("XHS_SEARCH_TEST_BROWSER")
	if bin == "" {
		t.Skip("set XHS_SEARCH_TEST_BROWSER for browser fixture regression")
	}
	control, err := launcher.New().Bin(bin).Headless(true).Leakless(false).Launch()
	if err != nil {
		t.Fatal(err)
	}
	browser := rod.New().ControlURL(control)
	if err := browser.Connect(); err != nil {
		t.Fatal(err)
	}
	defer browser.Close()

	for _, test := range []struct{ name, script, body, query, want string }{
		{"dynamic_dom_and_network", `window.__INITIAL_STATE__={search:{feeds:{value:[]}}};
		setInterval(()=>document.body.dataset.tick=Date.now(),10);
		setTimeout(()=>{window.__INITIAL_STATE__.search.feeds.value=[{id:'fixture-note',modelType:"note",noteCard:{}}];
		document.body.insertAdjacentHTML('beforeend','<section class="note-item"><a href="/explore/fixture-note">note</a></section>')},100);`, `<img src="/slow.png">`, "test", ""},
		{"plain_array", `window.__INITIAL_STATE__={search:{feeds:[{id:'fixture-note',modelType:"note",noteCard:{}}]}};`, `<section class="note-item"><a href="/explore/fixture-note">note</a></section>`, "test", ""},
		{"missing_model_type", `window.__INITIAL_STATE__={search:{feeds:[{id:'fixture-note',noteCard:{}}]}};`, `<section class="note-item"><a href="/explore/fixture-note">note</a></section>`, "test", "超时"},
		{"initial_empty_ref_is_not_done", `window.__INITIAL_STATE__={search:{feeds:{value:[]}}};`, "", "test", "超时"},
		{"homepage_state_is_not_search", `window.__INITIAL_STATE__={feed:{feeds:{value:[{id:'fixture-note'}]}}};`, "", "test", "超时"},
		{"wrong_keyword", `window.__INITIAL_STATE__={search:{feeds:{value:[{id:'fixture-note',modelType:"note",noteCard:{}}]}}};`, `<section class="note-item"><a href="/explore/fixture-note">note</a></section>`, "other", "超时"},
		{"stale_state_without_matching_card", `window.__INITIAL_STATE__={search:{feeds:{value:[{id:'old',modelType:"note",noteCard:{}}]}}};`, `<section class="note-item"><a href="/explore/new">note</a></section>`, "test", "超时"},
		{"confirmed_empty", `window.__INITIAL_STATE__={search:{feeds:{value:[]}}};`, `<div class="search-empty">暂无搜索结果</div>`, "test", ""},
		{"captcha", "", `<div class="captcha-modal">验证</div>`, "test", "captcha_visible"},
		{"rate_limit", "", `<div role="alert">请求频繁</div>`, "test", "access_frequency"},
		{"restricted", "", `<div class="error-page">访问受限</div>`, "test", "access_restricted"},
		{"device_verify", "", `<div class="security-page">请完成设备验证</div>`, "test", "device_verification"},
		{"security_verify", "", `<div class="verify-modal">安全验证</div>`, "test", "security_verification"},
		{"login", "", `<div class="login-container">登录</div>`, "test", "login_required"},
	} {
		t.Run(test.name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == "/slow.png" {
					<-r.Context().Done()
					return
				}
				w.Header().Set("Content-Type", "text/html; charset=utf-8")
				fmt.Fprintf(w, "<html><body>%s<script>%s</script></body></html>", test.body, test.script)
			}))
			defer server.Close()
			page, err := browser.Page(proto.TargetCreateTarget{})
			if err != nil {
				t.Fatal(err)
			}
			defer page.Close()
			if err := navigateSearch(page, server.URL+"/search_result?keyword="+test.query); err != nil {
				t.Fatal(err)
			}
			err = waitSearchReady(page, "test", 900*time.Millisecond)
			if test.want == "" && err != nil {
				t.Fatal(err)
			}
			if test.want != "" && (err == nil || !strings.Contains(err.Error(), test.want)) {
				t.Fatalf("wanted %q, got %v", test.want, err)
			}
		})
	}
	page, err := browser.Page(proto.TargetCreateTarget{})
	if err != nil {
		t.Fatal(err)
	}
	defer page.Close()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		fmt.Fprint(w, `<script>window.__INITIAL_STATE__={search:{feeds:[{id:"old",modelType:"note",noteCard:{}}]}}</script>
			<section class="note-item"><a href="/explore/old">old</a></section>`)
	}))
	defer server.Close()
	for _, test := range []struct{ name, keyword, script, want string }{
		{"unchanged", "test", "", ""},
		{"pagination_append", "test", `s.feeds.push({id:"extra",modelType:"note",noteCard:{}}); a.insertAdjacentHTML("afterend",'<a href="/explore/extra">extra</a>')`, ""},
		{"stale_card", "test", `s.feeds=[{id:"new",modelType:"note",noteCard:{}}]`, ""},
		{"wrong_filter_keyword", "other", `s.feeds=[{id:"new",modelType:"note",noteCard:{}}]; a.href="/explore/new"`, ""},
		{"matched_change", "test", `s.feeds={value:[{id:"new",modelType:"note",noteCard:{}}]}; a.href="/search_result/new"`, "confirmed"},
		{"transient_empty", "test", `s.feeds=[]; a.remove()`, ""},
		{"empty_stale_card", "test", `s.feeds=[]; empty()`, ""},
		{"empty_wrong_keyword", "other", `s.feeds=[]; a.remove(); empty()`, ""},
		{"filter_refresh_to_empty", "test", `s.feeds=[]; a.remove(); empty()`, "confirmed"},
		{"filter_verification", "test", `s.feeds=[{id:"new",modelType:"note",noteCard:{}}]; a.href="/explore/new"; document.body.className="captcha"`, "verification_required"},
		{"filter_login", "test", `document.body.className="login-modal"`, "login_required"},
	} {
		t.Run(test.name, func(t *testing.T) {
			if err := navigateSearch(page, server.URL+"/search_result?keyword=test"); err != nil {
				t.Fatal(err)
			}
			if err := waitSearchReady(page, "test", time.Second); err != nil {
				t.Fatal(err)
			}
			before, err := readSearchPage(page, "test", false)
			if err != nil {
				t.Fatal(err)
			}
			page.MustEval(`() => {
				const s = window.__INITIAL_STATE__.search, a = document.querySelector('a');
				const empty = () => document.body.insertAdjacentHTML('beforeend','<div class="search-empty">暂无结果</div>');
			` + test.script + `}`)
			ids, err := waitFeedsChanged(page, test.keyword, before, 40*time.Millisecond)
			if test.want == "" || test.want == "confirmed" {
				if err != nil || (ids != nil) != (test.want == "confirmed") {
					t.Fatalf("ids %q, error %v", ids, err)
				}
				if ids != nil {
					final, err := readSearchPage(page, test.keyword, true)
					if err != nil || !slices.Equal(final.IDs, ids) || final.Feeds == nil {
						t.Fatal("missing final snapshot")
					}
					notes := onlyNotes(final.Feeds)
					if len(notes) != len(ids) {
						t.Fatal("upstream output differs from confirmed notes")
					}
					for i, note := range notes {
						if note.ID != ids[i] {
							t.Fatal("upstream output order differs from confirmed notes")
						}
					}
				}
			} else if err == nil || !strings.Contains(err.Error(), test.want) {
				t.Fatalf("expected %s, got %v", test.want, err)
			}
		})
	}
	t.Run("filter_panel_access", func(t *testing.T) {
		page.MustEval(`() => document.body.className = ""`)
		if el, err := waitSearchControl(page, "test", "section.note-item", time.Second); err != nil || el == nil {
			t.Fatal("existing control missing", err)
		}
		if _, err := waitSearchControl(page, "test", ".missing", 40*time.Millisecond); err == nil || !strings.Contains(err.Error(), "filter_unavailable") {
			t.Fatal("expected unavailable control", err)
		}
		page.MustEval(`() => document.body.className = "captcha"`)
		if _, err := waitSearchControl(page, "test", ".missing", time.Second); err == nil || !strings.Contains(err.Error(), "verification_required") {
			t.Fatal("missing verification signal", err)
		}
	})
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := waitSearchReady(page.Context(ctx), "test", time.Second); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancellation lost: %v", err)
	}
}
