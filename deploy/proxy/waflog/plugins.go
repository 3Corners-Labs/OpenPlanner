package waflog

// The WAF and its rules, built into the proxy with this module (xcaddy --with): coraza-caddy
// registers the `coraza_waf` directive, and the OWASP Core Rule Set is the version go.mod
// requires, so Renovate proposes every CRS release (ADR 0129 point 5, ADR 0051).
import (
	_ "github.com/corazawaf/coraza-caddy/v2"
	_ "github.com/corazawaf/coraza-coreruleset/crs/v4"
)
