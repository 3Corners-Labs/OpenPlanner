package waflog

import (
	"os"
	"strings"
	"testing"
)

// shipped returns the Coraza directives of ../waf.caddy as the proxy runs them in block mode,
// with the exclusions read from ../waf-exclusions.conf, so these tests run the shipped rules.
func shipped(t *testing.T) string {
	t.Helper()
	text, err := os.ReadFile("../waf.caddy")
	if err != nil {
		t.Fatal(err)
	}
	_, block, found := strings.Cut(string(text), "directives `")
	if !found {
		t.Fatal("no directives in waf.caddy")
	}
	block, _, _ = strings.Cut(block, "`")
	block = strings.ReplaceAll(block, "{args[0]}", "On")
	return strings.ReplaceAll(block, "/etc/caddy/waf-exclusions.conf", "../waf-exclusions.conf")
}

const injection = "1' UNION SELECT password FROM staff --"

// attacksIn returns the attack classes the shipped rules find in one POST.
func attacksIn(t *testing.T, uri, body string) map[string]bool {
	t.Helper()
	found := map[string]bool{}
	for _, message := range findings(t, shipped(t), uri, body) {
		if fields, ok := Reduce(message); ok {
			for _, field := range fields {
				if field.Key == "attack" {
					found[field.String] = true
				}
			}
		}
	}
	return found
}

func TestTheBookingPageIsInspected(t *testing.T) {
	if !attacksIn(t, "/g/demo/book", "last_name="+injection)["sqli"] {
		t.Fatal("an injection on the booking page should be found")
	}
}

func TestThePortalsTextFieldsAreNotRead(t *testing.T) {
	if found := attacksIn(t, "/admin/groups/demo/texts", "body="+injection); len(found) != 0 {
		t.Fatalf("a portal text field should not be read: %v", found)
	}
}

func TestThePortalsQueryIsStillInspected(t *testing.T) {
	// A GET: a POST under /admin/ stops reading every argument's value, the query's too, because
	// the Core Rule Set's rules name ARGS, which holds both.
	if !attacksIn(t, "/admin/groups?q="+strings.ReplaceAll(injection, " ", "%20"), "")["sqli"] {
		t.Fatal("the portal's query is not a text field and should be inspected")
	}
}

func TestALoginPasswordIsNotRead(t *testing.T) {
	uri := "/idp/realms/openplanner/login-actions/authenticate"
	if found := attacksIn(t, uri, "username=demo&password="+injection); len(found) != 0 {
		t.Fatalf("a password should not be read: %v", found)
	}
	if !attacksIn(t, uri, "username="+injection+"&password=x")["sqli"] {
		t.Fatal("the user name is no password and should be inspected")
	}
}

func TestAPathThatOnlyStartsLikeAnExcludedOneIsInspected(t *testing.T) {
	// The exclusions match the path after decoding and removing dot segments: a request whose
	// raw path begins with /admin/ or /idp/ but leads elsewhere keeps every rule.
	for _, uri := range []string{"/admin/../g/demo/book", "/admin/%2e%2e/g/demo/book", "/idp/../g/demo/book"} {
		if !attacksIn(t, uri, "last_name="+injection+"&password="+injection)["sqli"] {
			t.Fatalf("%s is the booking page and should be inspected", uri)
		}
	}
}
