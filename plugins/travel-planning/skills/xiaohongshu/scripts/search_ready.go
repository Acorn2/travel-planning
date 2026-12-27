// Local modification of xpzouying/xiaohongshu-mcp (Apache-2.0).
// Wait for this query's rendered search data, not a quiet network or DOM.
package xiaohongshu

import (
	"context"
	"encoding/json"
	"fmt"
	"slices"
	"time"

	"github.com/go-rod/rod"
)

const searchReadyJS = `(keyword, capture) => {
	const visible = el => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
	const alerts = [...document.querySelectorAll('[role="alert"], .error-page, .security-page, .verify-modal')].filter(visible);
	for (const [status, pattern] of [
		['access_frequency', /(?:访问|操作|请求)(?:过于)?频繁|too many requests/i],
		['access_restricted', /限制访问|访问受限|异常访问/],
		['device_verification', /设备验证/],
		['security_verification', /安全验证/],
	]) {
		if (alerts.some(el => pattern.test(el.textContent))) return JSON.stringify({status});
	}
	if ([...document.querySelectorAll('[class*="captcha"], #captcha')].some(visible))
		return JSON.stringify({status: 'captcha_visible'});
	if ([...document.querySelectorAll('.verify-modal')].some(visible))
		return JSON.stringify({status: 'verification_required'});
	if ([...document.querySelectorAll('.login-container, .login-modal')].some(visible))
		return JSON.stringify({status: 'login_required'});
	if (location.pathname !== '/search_result' || new URL(location.href).searchParams.get('keyword') !== keyword)
		return JSON.stringify({status: 'waiting'});
	const f = window.__INITIAL_STATE__?.search?.feeds;
	const feeds = Array.isArray(f) ? f : (f?.value !== undefined ? f.value : f?._value);
	if (!Array.isArray(feeds)) return JSON.stringify({status: 'waiting'});
	const links = [...document.querySelectorAll('section.note-item a[href]')].filter(visible);
	// onlyNotes in the pinned server drops rows without an explicit note model type.
	const notes = feeds.filter(f => f?.id && f.noteCard && f.modelType === 'note');
	const ids = notes.map(f => f.id);
	const rendered = links.flatMap(a => {
		try {
			const m = new URL(a.href).pathname.match(/^\/(?:explore|search_result)\/([^/]+)/);
			return m ? [m[1]] : [];
		} catch { return []; }
	});
	const ready = rendered.length > 0 && rendered.every(id => ids.includes(id));
	const empty = feeds.length === 0 && !links.length &&
		[...document.querySelectorAll('.search-empty, .empty-container, .empty')]
		.some(el => visible(el) && /暂无|没有|未找到|无结果/.test(el.textContent));
	if (!ready && !empty) return JSON.stringify({status: 'waiting'});
	return JSON.stringify({status: empty ? 'empty' : 'ready', ids,
		rendered: JSON.stringify([...new Set(rendered)]), feeds: capture ? notes : undefined});
}`

func navigateSearch(page *rod.Page, target string) error {
	ctx, cancel := context.WithTimeout(page.GetContext(), 30*time.Second)
	defer cancel()
	// Navigate waits for the navigation response; lazy images need not finish.
	if err := page.Context(ctx).Navigate(target); err != nil {
		return fmt.Errorf("搜索页面导航失败: %w", err)
	}
	return nil
}

type searchState struct {
	Status   string
	IDs      []string
	Rendered string
	Feeds    []Feed
}

func readSearchPage(page *rod.Page, keyword string, capture bool) (searchState, error) {
	var state searchState
	result, err := page.Eval(searchReadyJS, keyword, capture)
	if err != nil {
		return state, fmt.Errorf("读取搜索页面状态失败: %w", err)
	}
	if err := json.Unmarshal([]byte(result.Value.Str()), &state); err != nil {
		return state, fmt.Errorf("搜索页面状态格式无效")
	}
	switch state.Status {
	case "login_required":
		return state, fmt.Errorf("login_required: 小红书登录失效，请重新登录")
	case "verification_required", "captcha_visible", "access_frequency", "access_restricted", "device_verification", "security_verification":
		return state, fmt.Errorf("verification_required: %s", state.Status)
	}
	return state, nil
}

// A missing filter control and a login or verification prompt need different recovery.
func waitSearchControl(page *rod.Page, keyword, selector string, timeout time.Duration) (*rod.Element, error) {
	deadline := time.NewTimer(timeout)
	defer deadline.Stop()
	ticker := time.NewTicker(200 * time.Millisecond)
	defer ticker.Stop()
	for {
		if _, err := readSearchPage(page, keyword, false); err != nil {
			return nil, err
		}
		found, element, err := page.Has(selector)
		if err != nil || found {
			return element, err
		}
		select {
		case <-page.GetContext().Done():
			return nil, page.GetContext().Err()
		case <-deadline.C:
			return nil, fmt.Errorf("filter_unavailable: 筛选控件不可用")
		case <-ticker.C:
		}
	}
}

func waitFeedsChanged(page *rod.Page, keyword string, before searchState, timeout time.Duration) ([]string, error) {
	deadline := time.NewTimer(timeout)
	defer deadline.Stop()
	ticker := time.NewTicker(300 * time.Millisecond)
	defer ticker.Stop()
	for {
		now, err := readSearchPage(page, keyword, false)
		if err != nil {
			return nil, err
		}
		// Do not mistake loading another page at the end of the original list for a refresh.
		appended := len(before.IDs) > 0 && len(now.IDs) > len(before.IDs) &&
			slices.Equal(before.IDs, now.IDs[:len(before.IDs)])
		if before.IDs != nil && now.IDs != nil && !appended && !slices.Equal(now.IDs, before.IDs) && now.Rendered != before.Rendered {
			return now.IDs, nil
		}
		select {
		case <-page.GetContext().Done():
			return nil, page.GetContext().Err()
		case <-deadline.C:
			return nil, nil
		case <-ticker.C:
		}
	}
}

func waitSearchReady(page *rod.Page, keyword string, timeout time.Duration) error {
	ctx, cancel := context.WithTimeout(page.GetContext(), timeout)
	defer cancel()
	page = page.Context(ctx)
	ticker := time.NewTicker(300 * time.Millisecond)
	defer ticker.Stop()
	for {
		state, err := readSearchPage(page, keyword, false)
		if err != nil {
			if ctx.Err() != nil {
				return fmt.Errorf("等待搜索数据就绪超时或取消: %w", ctx.Err())
			}
			return err
		}
		if state.IDs != nil {
			return nil
		}
		select {
		case <-ctx.Done():
			return fmt.Errorf("等待搜索数据就绪超时或取消: %w", ctx.Err())
		case <-ticker.C:
		}
	}
}
