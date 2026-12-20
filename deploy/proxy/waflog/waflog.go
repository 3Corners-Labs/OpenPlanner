// Package waflog is the bundled proxy's log encoder for the WAF's findings (ADR 0129 step 4).
//
// Coraza writes every finding as one log message that holds the request's URI (with the
// management token of /b/m/{ref} and any query string), the visitor's address and up to 200
// bytes of the matched data, which can be what a participant typed. Caddy cannot filter a
// message, only fields, so this encoder sits in front of Caddy's JSON encoder in every log of
// the proxy and rewrites each line of the WAF's logger before anything is written:
//
//	Coraza's message ─► parse ─► "WAF finding" with only rule_id, action, phase, severity,
//	                             attack, score, part, path_class, client_ip ─► JSON
//
// Every value it keeps is a number, an address or a word from a closed list; the URI becomes a
// path class, the matched data the part of the request it was found in. Any other line of the
// WAF's logger keeps its message (Coraza's own constant text) and loses its fields. Lines of
// every other logger pass unchanged. OpenPlanner's worker reads the result, turns the address
// into the caller pseudonym (ADR 0053) and logs the finding as a security event (step 3).
package waflog

import (
	"net"
	"regexp"
	"strconv"
	"strings"

	"github.com/caddyserver/caddy/v2"
	"github.com/caddyserver/caddy/v2/caddyconfig/caddyfile"
	"github.com/caddyserver/caddy/v2/modules/logging"
	"go.uber.org/zap"
	"go.uber.org/zap/buffer"
	"go.uber.org/zap/zapcore"
)

// LoggerName is the logger of coraza-caddy, its module's ID.
const LoggerName = "http.handlers.waf"

// FindingMessage is the message of every rewritten finding.
const FindingMessage = "WAF finding"

// UnreducedMessage replaces a line of Coraza's rule format that Reduce cannot read (a later
// format, an id that is no number): its text may hold the URI and the matched data, so it is
// never written, only that it happened.
const UnreducedMessage = "WAF line not reduced"

// violationMessage is coraza-caddy's own line for a block, which repeats the blocking rule's
// finding with the URI and address as fields; the finding itself is enough.
const violationMessage = "WAF rule violation detected"

func init() {
	caddy.RegisterModule(Encoder{})
}

// Encoder rewrites the WAF's lines and writes every line as JSON.
type Encoder struct {
	zapcore.Encoder `json:"-"`
	logging.LogEncoderConfig

	config zapcore.EncoderConfig
}

// CaddyModule returns the Caddy module information.
func (Encoder) CaddyModule() caddy.ModuleInfo {
	return caddy.ModuleInfo{
		ID:  "caddy.logging.encoders.waf_finding",
		New: func() caddy.Module { return new(Encoder) },
	}
}

// Provision sets up the JSON encoder this one wraps.
func (e *Encoder) Provision(_ caddy.Context) error {
	e.config = e.ZapcoreEncoderConfig()
	e.Encoder = zapcore.NewJSONEncoder(e.config)
	return nil
}

// UnmarshalCaddyfile reads `waf_finding { <the json encoder's subdirectives> }`.
func (e *Encoder) UnmarshalCaddyfile(d *caddyfile.Dispenser) error {
	d.Next() // the encoder's name
	if d.NextArg() {
		return d.ArgErr()
	}
	return e.LogEncoderConfig.UnmarshalCaddyfile(d)
}

// Clone keeps the configuration with the cloned JSON encoder.
func (e Encoder) Clone() zapcore.Encoder {
	return Encoder{Encoder: e.Encoder.Clone(), LogEncoderConfig: e.LogEncoderConfig, config: e.config}
}

// EncodeEntry writes a WAF line as its reduced form and any other line unchanged.
//
// A WAF line is encoded by a fresh JSON encoder, so context fields that a logger added with
// With() (Coraza's rule and variable names) are left out as well. A line in Coraza's rule
// format that does not reduce fails closed: its message becomes UnreducedMessage.
func (e Encoder) EncodeEntry(ent zapcore.Entry, fields []zapcore.Field) (*buffer.Buffer, error) {
	if ent.LoggerName != LoggerName && !strings.HasPrefix(ent.LoggerName, LoggerName+".") {
		if ruleFormat(ent.Message) {
			ent.Message = UnreducedMessage
			return zapcore.NewJSONEncoder(e.config).EncodeEntry(ent, nil)
		}
		return e.Encoder.EncodeEntry(ent, fields)
	}
	if ent.Message == violationMessage {
		return buffers.Get(), nil
	}
	reduced, ok := Reduce(ent.Message)
	plain := zapcore.NewJSONEncoder(e.config)
	if !ok {
		if ruleFormat(ent.Message) {
			ent.Message = UnreducedMessage
		}
		return plain.EncodeEntry(ent, nil)
	}
	ent.Message = FindingMessage
	return plain.EncodeEntry(ent, reduced)
}

// ruleFormat reports whether message is written in Coraza's rule format, whose bracketed
// fields carry the request's URI and the data a rule matched.
func ruleFormat(message string) bool {
	return strings.HasPrefix(message, "[client ") || strings.Contains(message, "Coraza:") ||
		strings.Contains(message, `[uri "`) || strings.Contains(message, `[data "`)
}

// buffers hands out the empty buffer written for a line that is dropped.
var buffers = buffer.NewPool()

var (
	clientPattern = regexp.MustCompile(`^\[client "((?:[^"\\]|\\.)*)"\] Coraza: `)
	actionPattern = regexp.MustCompile(`^Coraza: (Warning\.|Access (denied|dropped|allowed|redirected) \(phase ([1-5])\)\.)`)
	fieldPattern  = regexp.MustCompile(`\[([a-z_0-9]+) "((?:[^"\\]|\\.)*)"\]`)
	attackTag     = regexp.MustCompile(`^attack-([a-z0-9-]{1,40})$`)
	scorePattern  = regexp.MustCompile(`Total Score: ([0-9]{1,6})`)
	partPattern   = regexp.MustCompile(`found within ([A-Z_]+)`)
)

var severities = map[string]bool{
	"emergency": true, "alert": true, "critical": true, "error": true,
	"warning": true, "notice": true, "info": true, "debug": true,
}

var actions = map[string]string{
	"denied": "blocked", "dropped": "blocked", "allowed": "allowed", "redirected": "redirected",
}

// pathClasses names each first path segment of OpenPlanner's routes; any other is "other".
var pathClasses = map[string]string{
	"admin":    "portal",
	"idp":      "login",
	"login":    "login",
	"logout":   "login",
	"g":        "booking-page",
	"b":        "booking-management",
	"api":      "api",
	"webhooks": "webhook",
	"static":   "static",
}

// parts names the part of the request each Coraza collection belongs to.
var parts = map[string]string{
	"ARGS": "arguments", "ARGS_GET": "arguments", "ARGS_POST": "arguments",
	"ARGS_NAMES": "arguments", "ARGS_GET_NAMES": "arguments", "ARGS_POST_NAMES": "arguments",
	"REQUEST_HEADERS": "headers", "REQUEST_HEADERS_NAMES": "headers",
	"REQUEST_COOKIES": "cookies", "REQUEST_COOKIES_NAMES": "cookies",
	"REQUEST_URI": "uri", "REQUEST_URI_RAW": "uri", "REQUEST_FILENAME": "uri",
	"REQUEST_BASENAME": "uri", "REQUEST_LINE": "uri", "QUERY_STRING": "uri",
	"REQUEST_METHOD": "uri", "REQUEST_PROTOCOL": "uri",
	"REQUEST_BODY": "body", "XML": "body", "JSON": "body", "FILES": "body", "FILES_NAMES": "body",
}

// Reduce returns the fields kept of one Coraza finding message, or false when the message is
// no finding (another line of the WAF's logger).
//
// The message is `[client "<address>"] Coraza: <action>. <rule message> [file "…"] [line "…"]
// [id "…"] … [data "…"] [severity "…"] … [tag "…"]… [hostname "…"] [uri "…"] [unique_id "…"]`.
// Coraza quotes every bracketed value and escapes the rule message, so request data cannot end
// a value or forge a field; each field is read once, at its first occurrence. The part of the
// request comes from the rule's own logdata ("found within ARGS:…"): a visitor can make it name
// another part, never anything but a word of the closed list.
func Reduce(message string) ([]zapcore.Field, bool) {
	client := clientPattern.FindStringSubmatch(message)
	if client == nil {
		return nil, false
	}
	rest := message[len(client[0])-len("Coraza: "):]
	action := actionPattern.FindStringSubmatch(rest)
	if action == nil {
		return nil, false
	}
	values := map[string]string{}
	var tags []string
	for _, match := range fieldPattern.FindAllStringSubmatch(rest, -1) {
		value, err := strconv.Unquote(`"` + match[2] + `"`)
		if err != nil {
			continue
		}
		if match[1] == "tag" {
			tags = append(tags, value)
			continue
		}
		if _, seen := values[match[1]]; !seen {
			values[match[1]] = value
		}
	}
	id, err := strconv.Atoi(values["id"])
	if err != nil || id <= 0 {
		return nil, false
	}
	kept := []zapcore.Field{zap.Int("rule_id", id)}
	if action[2] == "" {
		kept = append(kept, zap.String("action", "warned"))
	} else {
		phase, _ := strconv.Atoi(action[3])
		kept = append(kept, zap.String("action", actions[action[2]]), zap.Int("phase", phase))
	}
	if severity := values["severity"]; severities[severity] {
		kept = append(kept, zap.String("severity", severity))
	}
	if attack := attackOf(tags); attack != "" {
		kept = append(kept, zap.String("attack", attack))
	}
	if score := scorePattern.FindStringSubmatch(values["msg"]); score != nil {
		number, _ := strconv.Atoi(score[1])
		kept = append(kept, zap.Int("score", number))
	}
	if found := partPattern.FindStringSubmatch(values["data"]); found != nil {
		if part, known := parts[found[1]]; known {
			kept = append(kept, zap.String("part", part))
		}
	}
	kept = append(kept, zap.String("path_class", PathClass(values["uri"])))
	if address, err := strconv.Unquote(`"` + client[1] + `"`); err == nil && net.ParseIP(address) != nil {
		kept = append(kept, zap.String("client_ip", address))
	}
	return kept, true
}

// attackOf returns the rule's attack class from its CRS tags: the first `attack-*` tag without
// its prefix, "anomaly-evaluation" for the rules that add up the scores, or nothing.
func attackOf(tags []string) string {
	evaluation := false
	for _, tag := range tags {
		if match := attackTag.FindStringSubmatch(tag); match != nil {
			return match[1]
		}
		if tag == "anomaly-evaluation" {
			evaluation = true
		}
	}
	if evaluation {
		return "anomaly-evaluation"
	}
	return ""
}

// PathClass returns the class of a request URI: what its first path segment names, never the
// path itself.
func PathClass(uri string) string {
	path, _, _ := strings.Cut(uri, "?")
	segment, _, _ := strings.Cut(strings.TrimPrefix(path, "/"), "/")
	if class, known := pathClasses[segment]; known {
		return class
	}
	return "other"
}

// Interface guards.
var (
	_ zapcore.Encoder       = (*Encoder)(nil)
	_ caddy.Provisioner     = (*Encoder)(nil)
	_ caddyfile.Unmarshaler = (*Encoder)(nil)
)
