package api

import (
	"bytes"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/mitrichev/atomapper/backend/internal/jobs"
)

func TestCloudRequiresPersonalKey(t *testing.T) {
	t.Setenv("POLZA_API_KEY", "unused-server-key")
	t.Setenv("LLM_HTTP_PROXY", "http://proxy-user:proxy-password@localhost:9999")
	router := NewRouter(&jobs.Service{})

	status := httptest.NewRecorder()
	router.ServeHTTP(status, httptest.NewRequest(http.MethodGet, "/api/llm", nil))
	if status.Code != http.StatusOK || status.Body.String() != `{"api_key_required":true}` {
		t.Fatalf("unexpected public LLM status: %d %s", status.Code, status.Body.String())
	}

	var body bytes.Buffer
	form := multipart.NewWriter(&body)
	for _, field := range []string{"reactant", "product"} {
		part, err := form.CreateFormFile(field, field+".xyz")
		if err != nil {
			t.Fatal(err)
		}
		if _, err := part.Write([]byte("1\n\nH 0 0 0\n")); err != nil {
			t.Fatal(err)
		}
	}
	if err := form.Close(); err != nil {
		t.Fatal(err)
	}
	request := httptest.NewRequest(http.MethodPost, "/api/jobs", &body)
	request.Header.Set("Content-Type", form.FormDataContentType())
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	if response.Code != http.StatusBadRequest || !bytes.Contains(response.Body.Bytes(), []byte("personal Polza API key is required")) {
		t.Fatalf("unexpected response to missing key: %d %s", response.Code, response.Body.String())
	}
}
