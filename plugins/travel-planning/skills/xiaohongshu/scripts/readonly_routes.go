// Local modification of xpzouying/xiaohongshu-mcp (Apache-2.0).
// Replacement for upstream routes.go: loopback-only, Bearer-authenticated, read-only MCP without wildcard CORS or REST write routes.
package main

import (
	"context"
	"net"
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func travelLocalConfig(address, token string) bool {
	host, port, err := net.SplitHostPort(address)
	return err == nil && port != "" && (host == "127.0.0.1" || host == "::1") && strings.TrimSpace(token) != ""
}

func setupRoutes(app *AppServer) *gin.Engine {
	gin.SetMode(gin.ReleaseMode)
	router := gin.New()
	router.Use(gin.Recovery())
	router.GET("/health", func(c *gin.Context) { c.Status(http.StatusOK) })
	if strings.TrimSpace(app.authToken) == "" {
		return router
	}
	handler := mcp.NewStreamableHTTPHandler(func(*http.Request) *mcp.Server {
		return app.mcpServer
	}, &mcp.StreamableHTTPOptions{Stateless: true, JSONResponse: true})
	router.POST("/mcp", authMiddleware(app.authToken), gin.WrapH(handler))
	return router
}

// Keep the read-only registration list explicit across upstream upgrades.
func registerTravelTools(server *mcp.Server, app *AppServer) {
	read := func(name string) *mcp.Tool {
		return &mcp.Tool{Name: name, Annotations: &mcp.ToolAnnotations{ReadOnlyHint: true}}
	}
	mcp.AddTool(server, read("check_login_status"),
		withPanicRecovery("check_login_status", func(ctx context.Context, _ *mcp.CallToolRequest, _ struct{}) (*mcp.CallToolResult, any, error) {
			return convertToMCPResult(app.handleCheckLoginStatus(ctx)), nil, nil
		}))
	mcp.AddTool(server, read("search_feeds"),
		withPanicRecovery("search_feeds", func(ctx context.Context, _ *mcp.CallToolRequest, args SearchFeedsArgs) (*mcp.CallToolResult, any, error) {
			return convertToMCPResult(app.handleSearchFeeds(ctx, args)), nil, nil
		}))
	mcp.AddTool(server, read("get_feed_detail"),
		withPanicRecovery("get_feed_detail", func(ctx context.Context, _ *mcp.CallToolRequest, args FeedDetailArgs) (*mcp.CallToolResult, any, error) {
			argsMap := map[string]any{
				"feed_id":           args.FeedID,
				"xsec_token":        args.XsecToken,
				"load_all_comments": args.LoadAllComments,
			}
			if args.LoadAllComments {
				argsMap["click_more_replies"] = args.ClickMoreReplies
				limit := args.Limit
				if limit <= 0 {
					limit = 20
				}
				argsMap["max_comment_items"] = limit
				replyLimit := args.ReplyLimit
				if replyLimit <= 0 {
					replyLimit = 10
				}
				argsMap["max_replies_threshold"] = replyLimit
				if args.ScrollSpeed != "" {
					argsMap["scroll_speed"] = args.ScrollSpeed
				}
			}
			return convertToMCPResult(app.handleGetFeedDetail(ctx, argsMap)), nil, nil
		}))
}
