package waflog

import (
	"encoding/json"
	"strconv"
	"strings"
	"testing"

	"github.com/caddyserver/caddy/v2"
	corazaconf "github.com/corazawaf/coraza-coreruleset/coraza/v3"
	coreruleset "github.com/corazawaf/coraza-coreruleset/crs/v4"
	"github.com/corazawaf/coraza/v3"
	"github.com/corazawaf/coraza/v3/types"
	"github.com/jcchavezs/mergefs"
	mergefsio "github.com/jcchavezs/mergefs/io"
	"go.uber.org/zap"
	"go.uber.org/zap/zapcore"
)

// secret is what a finding must never carry: a management token, an email address and the
// visitor's address in a message.
const (
	token   = "Zx9TokenThatMustNeverReachALog0123"
	email   = "jan@voorbeeld.nl"
	visitor = "203.0.113.7"
)

// findings sends one browser-like request through a WAF with the given directives and returns
// Coraza's messages for it, as coraza-caddy hands them to its logger: a POST with the body, or a
// GET when the body is empty.
func findings(t *testing.T, directives, uri, body string) []string {
	t.Helper()
	var messages []string
	config := coraza.NewWAFConfig().
		WithRootFS(mergefs.Merge(coreruleset.FS, corazaconf.FS, mergefsio.OSFS)).
		WithErrorCallback(func(rule types.MatchedRule) { messages = append(messages, rule.ErrorLog()) }).
		WithDirectives(directives)
	waf, err := coraza.NewWAF(config)
	if err != nil {
		t.Fatal(err)
	}
	tx := waf.NewTransaction()
	defer tx.Close()
	tx.ProcessConnection(visitor, 50000, "198.51.100.1", 8443)
	method := "GET"
	if body != "" {
		method = "POST"
	}
	tx.ProcessURI(uri, method, "HTTP/1.1")
	tx.AddRequestHeader("Host", "portal.voorbeeld.nl")
	tx.AddRequestHeader("User-Agent", "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0")
	tx.AddRequestHeader("Accept", "text/html,application/xhtml+xml")
	if body != "" {
		tx.AddRequestHeader("Content-Type", "application/x-www-form-urlencoded")
		tx.AddRequestHeader("Content-Length", strconv.Itoa(len(body)))
	}
	if it := tx.ProcessRequestHeaders(); it == nil {
		if _, _, err := tx.WriteRequestBody([]byte(body)); err != nil {
			t.Fatal(err)
		}
		if _, err := tx.ProcessRequestBody(); err != nil {
			t.Fatal(err)
		}
	}
	tx.ProcessLogging()
	return messages
}

// encoded writes one entry of the WAF's logger through the encoder and returns the JSON line.
func encoded(t *testing.T, message string, fields ...zapcore.Field) map[string]any {
	t.Helper()
	enc := Encoder{}
	if err := enc.Provision(caddy.Context{}); err != nil {
		t.Fatal(err)
	}
	buf, err := enc.EncodeEntry(zapcore.Entry{LoggerName: LoggerName, Message: message, Level: zapcore.ErrorLevel}, fields)
	if err != nil {
		t.Fatal(err)
	}
	line := buf.String()
	for _, secret := range []string{token, email, visitor + "\"]", "voorbeeld.nl/"} {
		if strings.Contains(line, secret) {
			t.Fatalf("the line carries %q: %s", secret, line)
		}
	}
	if line == "" {
		return nil
	}
	var parsed map[string]any
	if err := json.Unmarshal([]byte(line), &parsed); err != nil {
		t.Fatalf("not JSON: %s", line)
	}
	return parsed
}

const ownRule = `SecRuleEngine On
SecRequestBodyAccess On
SecRule ARGS "@rx union\s+select" "id:942100,phase:2,deny,status:403,log,capture,` +
	`msg:'SQL Injection Attack Detected via libinjection',` +
	`logdata:'Matched Data: %{TX.0} found within %{MATCHED_VAR_NAME}: %{MATCHED_VAR}',` +
	`severity:'CRITICAL',tag:'application-multi',tag:'attack-sqli',tag:'OWASP_CRS'"`

func TestAFindingKeepsOnlyTheClosedFields(t *testing.T) {
	messages := findings(t, ownRule, "/b/m/"+token+"?email="+email, "q=1 union select "+email)
	if len(messages) != 1 {
		t.Fatalf("one finding expected, got %v", messages)
	}
	for _, secret := range []string{token, email, visitor} {
		if !strings.Contains(messages[0], secret) {
			t.Fatalf("the test needs Coraza's message to carry %q: %s", secret, messages[0])
		}
	}
	line := encoded(t, messages[0])
	want := map[string]any{
		"msg": FindingMessage, "rule_id": 942100.0, "action": "blocked", "phase": 2.0,
		"severity": "critical", "attack": "sqli", "part": "arguments",
		"path_class": "booking-management", "client_ip": visitor,
	}
	for key, value := range want {
		if line[key] != value {
			t.Errorf("%s = %v, want %v (%v)", key, line[key], value, line)
		}
	}
	for key := range line {
		switch key {
		case "level", "ts", "logger", "msg":
		default:
			if _, ok := want[key]; !ok {
				t.Errorf("unexpected field %s in %v", key, line)
			}
		}
	}
}

func TestTheCoreRuleSetReportsAnAttackAndItsScore(t *testing.T) {
	crs := "Include @coraza.conf-recommended\nInclude @crs-setup.conf.example\n" +
		"Include @owasp_crs/*.conf\nSecRuleEngine DetectionOnly"
	messages := findings(t, crs, "/g/demo?name="+email, "q=1' UNION SELECT password FROM staff --")
	attacks := map[string]bool{}
	evaluated := false
	for _, message := range messages {
		line := encoded(t, message)
		if line["msg"] != FindingMessage || line["action"] != "warned" {
			t.Fatalf("a warned finding expected: %v", line)
		}
		if line["path_class"] != "booking-page" {
			t.Errorf("path class %v", line["path_class"])
		}
		if attack, ok := line["attack"].(string); ok {
			attacks[attack] = true
		}
		if line["rule_id"] == 949110.0 {
			evaluated = line["score"] != nil
		}
	}
	if !attacks["sqli"] {
		t.Errorf("the CRS should find SQL injection: %v", messages)
	}
	if !evaluated {
		t.Errorf("the blocking evaluation 949110 should carry its score: %v", messages)
	}
}

func TestDataCannotForgeAField(t *testing.T) {
	message := `[client "` + visitor + `"] Coraza: Warning. Forged [file "x"] [line "1"] [id "941100"] ` +
		`[rev ""] [msg ""] [data "x\"] [severity \"emergency\"] [tag \"attack-forged\"] ` + email + `"] ` +
		`[severity "warning"] [tag "attack-xss"] [uri "/admin/x?q=` + email + `"] [unique_id "a"]`
	line := encoded(t, message)
	if line["severity"] != "warning" || line["attack"] != "xss" || line["path_class"] != "portal" {
		t.Fatalf("forged values were taken: %v", line)
	}
}

func TestAnotherWafLineKeepsItsMessageWithoutFields(t *testing.T) {
	line := encoded(t, "Failed to close the transaction", zap.String("uri", "/b/m/"+token))
	if line["msg"] != "Failed to close the transaction" || line["uri"] != nil {
		t.Fatalf("%v", line)
	}
}

func TestARuleLineThatDoesNotReduceKeepsNothingOfItsText(t *testing.T) {
	for _, message := range []string{
		`[client "203.0.113.9"] Coraza: Warning. no id [uri "/b/m/` + token + `"]`,
		`Coraza: Access denied, [data "Matched Data: ` + email + `"] [id "x"]`,
	} {
		line := encoded(t, message)
		if line["msg"] != UnreducedMessage {
			t.Fatalf("%v", line)
		}
		for key := range line {
			if key != "level" && key != "ts" && key != "logger" && key != "msg" {
				t.Fatalf("field %q kept: %v", key, line)
			}
		}
	}
}

func TestARuleLineOfAChildOrAnotherLoggerKeepsNoRequest(t *testing.T) {
	enc := Encoder{}
	if err := enc.Provision(caddy.Context{}); err != nil {
		t.Fatal(err)
	}
	// A child of the WAF's logger is the WAF: its line is reduced. Any other logger that writes
	// Coraza's rule format keeps only that it happened.
	for name, want := range map[string]string{LoggerName + ".rules": FindingMessage, "http.handlers.coraza": UnreducedMessage} {
		message := `[client "` + visitor + `"] Coraza: Warning. SQL Injection [id "942100"] [uri "/b/m/` + token + `"]`
		buf, err := enc.EncodeEntry(zapcore.Entry{LoggerName: name, Message: message}, []zapcore.Field{zap.String("uri", "/b/m/"+token)})
		if err != nil {
			t.Fatal(err)
		}
		line := buf.String()
		if strings.Contains(line, token) || !strings.Contains(line, `"msg":"`+want+`"`) {
			t.Fatalf("%s: %s", name, line)
		}
	}
}

func TestTheViolationLineIsDropped(t *testing.T) {
	if line := encoded(t, violationMessage, zap.String("uri", "/b/m/"+token)); line != nil {
		t.Fatalf("%v", line)
	}
}

func TestOtherLoggersPassUnchanged(t *testing.T) {
	enc := Encoder{}
	if err := enc.Provision(caddy.Context{}); err != nil {
		t.Fatal(err)
	}
	buf, err := enc.EncodeEntry(zapcore.Entry{LoggerName: "tls", Message: "certificate obtained"}, []zapcore.Field{zap.String("identifier", "portal.voorbeeld.nl")})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(buf.String(), `"identifier":"portal.voorbeeld.nl"`) {
		t.Fatalf("%s", buf.String())
	}
}

func TestPathClass(t *testing.T) {
	cases := map[string]string{
		"/admin/settings/proxy": "portal", "/idp/realms/x": "login", "/g/demo": "booking-page",
		"/b/m/" + token: "booking-management", "/api/v1/slots?x=1": "api", "/": "other",
		"/etc/passwd": "other", "admin": "portal", "/webhooks/x": "webhook",
	}
	for uri, want := range cases {
		if got := PathClass(uri); got != want {
			t.Errorf("PathClass(%q) = %q, want %q", uri, got, want)
		}
	}
}

func TestNoFinding(t *testing.T) {
	for _, message := range []string{
		"", "reusing existing WAF instance from pool", `[client "x"] Coraza: Warning. no id`,
		`[client "1.2.3.4"] something else [id "1"]`,
	} {
		if _, ok := Reduce(message); ok {
			t.Errorf("%q read as a finding", message)
		}
	}
}
