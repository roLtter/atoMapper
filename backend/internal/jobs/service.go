package jobs

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
	"github.com/redis/go-redis/v9"
)

type Status string

const (
	StatusQueued    Status = "queued"
	StatusRunning   Status = "running"
	StatusDone      Status = "done"
	StatusFailed    Status = "failed"
	StatusCancelled Status = "cancelled"
)

type Job struct {
	ID        string    `json:"job_id"`
	Status    Status    `json:"status"`
	Step      string    `json:"step"`
	Error     string    `json:"error,omitempty"`
	Kind      string    `json:"kind,omitempty"`
	CreatedAt time.Time `json:"created_at"`
}

type Service struct {
	cfg      Config
	rdb      *redis.Client
	store    *objectStore
	mu       sync.Mutex
	memory   map[string]*Job
	client   *http.Client
	activeMu sync.Mutex
	active   map[string]context.CancelFunc
}

func NewService(cfg Config) (*Service, error) {
	if err := os.MkdirAll(cfg.DataDir, 0o755); err != nil {
		return nil, err
	}
	s := &Service{
		cfg:    cfg,
		memory: map[string]*Job{},
		active: map[string]context.CancelFunc{},
		client: &http.Client{Timeout: 30 * time.Minute},
	}
	s.rdb = redis.NewClient(&redis.Options{Addr: cfg.RedisAddr})
	ctx, cancel := context.WithTimeout(context.Background(), 500*time.Millisecond)
	defer cancel()
	if err := s.rdb.Ping(ctx).Err(); err != nil {
		s.rdb = nil
	}
	store, err := newObjectStore(cfg)
	if err != nil {
		fmt.Printf("minio disabled: %v\n", err)
		store = nil
	}
	s.store = store
	return s, nil
}

func (s *Service) CreateMapJob(reactant, product []byte, model, apiKey string) (*Job, error) {
	apiKey = strings.TrimSpace(apiKey)
	if apiKey == "" {
		return nil, fmt.Errorf("a personal Polza API key is required")
	}
	if err := s.validatePair(reactant, product); err != nil {
		return nil, err
	}
	id := uuid.NewString()
	job := &Job{ID: id, Status: StatusQueued, Step: "queued", Kind: "map", CreatedAt: time.Now().UTC()}
	dir := filepath.Join(s.cfg.DataDir, id)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	if err := os.WriteFile(filepath.Join(dir, "reactant.xyz"), reactant, 0o644); err != nil {
		return nil, err
	}
	if err := os.WriteFile(filepath.Join(dir, "product.xyz"), product, 0o644); err != nil {
		return nil, err
	}
	meta := map[string]any{"model": model, "kind": "map"}
	b, _ := json.Marshal(meta)
	_ = os.WriteFile(filepath.Join(dir, "meta.json"), b, 0o644)
	if err := s.saveJob(job); err != nil {
		return nil, err
	}
	go s.runMap(id, reactant, product, model, apiKey)
	return job, nil
}

func (s *Service) CreateNormalizeJob(reactant, product []byte) (*Job, error) {
	if err := s.validatePair(reactant, product); err != nil {
		return nil, err
	}
	id := uuid.NewString()
	job := &Job{ID: id, Status: StatusQueued, Step: "queued", Kind: "normalize", CreatedAt: time.Now().UTC()}
	dir := filepath.Join(s.cfg.DataDir, id)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	meta := map[string]any{"kind": "normalize"}
	b, _ := json.Marshal(meta)
	_ = os.WriteFile(filepath.Join(dir, "meta.json"), b, 0o644)
	if err := s.saveJob(job); err != nil {
		return nil, err
	}
	go s.runNormalize(id, reactant, product)
	return job, nil
}

func (s *Service) CreateFromMappingJob(reactant, product, mapping []byte) (*Job, error) {
	return s.createMappingJob(reactant, product, mapping, nil)
}

func (s *Service) createMappingJob(reactant, product, mapping, preferred []byte) (*Job, error) {
	if err := s.validatePair(reactant, product); err != nil {
		return nil, err
	}
	if int64(len(mapping)) > s.cfg.MaxUploadBytes {
		return nil, fmt.Errorf("file too large")
	}
	id := uuid.NewString()
	job := &Job{ID: id, Status: StatusQueued, Step: "queued", Kind: "from-mapping", CreatedAt: time.Now().UTC()}
	dir := filepath.Join(s.cfg.DataDir, id)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return nil, err
	}
	if err := os.WriteFile(filepath.Join(dir, "reactant.xyz"), reactant, 0o644); err != nil {
		return nil, err
	}
	if err := os.WriteFile(filepath.Join(dir, "product.xyz"), product, 0o644); err != nil {
		return nil, err
	}
	if err := os.WriteFile(filepath.Join(dir, "mapping_in.json"), mapping, 0o644); err != nil {
		return nil, err
	}
	meta := map[string]any{"kind": "from-mapping"}
	b, _ := json.Marshal(meta)
	_ = os.WriteFile(filepath.Join(dir, "meta.json"), b, 0o644)
	if err := s.saveJob(job); err != nil {
		return nil, err
	}
	go s.runFromMapping(id, reactant, product, mapping, preferred)
	return job, nil
}

func (s *Service) resultInputs(id string) (reactant, product []byte, err error) {
	if parsed, parseErr := uuid.Parse(id); parseErr != nil || parsed.String() != id {
		return nil, nil, fmt.Errorf("invalid job ID")
	}
	job, err := s.GetJob(id)
	if err != nil || job.Status != StatusDone || job.Kind == "normalize" {
		return nil, nil, fmt.Errorf("source job is unavailable")
	}
	dir := filepath.Join(s.cfg.DataDir, id)
	reactant, err = os.ReadFile(filepath.Join(dir, "reactant_original.xyz"))
	if err != nil {
		return nil, nil, err
	}
	product, err = os.ReadFile(filepath.Join(dir, "product_original.xyz"))
	return reactant, product, err
}

func (s *Service) SelectCandidate(id string, index int) (*Job, error) {
	reactant, product, err := s.resultInputs(id)
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(filepath.Join(s.cfg.DataDir, id, "mapping.json"))
	if err != nil {
		return nil, err
	}
	var result struct {
		RawMapping []int    `json:"raw_mapping"`
		Confidence *float64 `json:"llm_confidence"`
		Candidates []struct {
			Mapping []int `json:"mapping"`
		} `json:"candidates"`
	}
	if err := json.Unmarshal(data, &result); err != nil {
		return nil, err
	}
	if index < 0 || index >= len(result.Candidates) || result.RawMapping == nil {
		return nil, fmt.Errorf("unknown mapping candidate")
	}
	proposal, err := json.Marshal(map[string]any{"mapping": result.RawMapping, "confidence": result.Confidence})
	if err != nil {
		return nil, err
	}
	preferred, err := json.Marshal(result.Candidates[index].Mapping)
	if err != nil {
		return nil, err
	}
	return s.createMappingJob(reactant, product, proposal, preferred)
}

func (s *Service) GetJob(id string) (*Job, error) {
	return s.loadJob(id)
}

func (s *Service) OpenFile(id, name string) (string, error) {
	if parsed, err := uuid.Parse(id); err != nil || parsed.String() != id {
		return "", fmt.Errorf("invalid job ID")
	}
	allowed := map[string]bool{
		"reactant_original.xyz": true,
		"product_original.xyz":  true,
		"reactant_mapped.xyz":   true,
		"product_mapped.xyz":    true,
		"reactant_norm.xyz":     true,
		"product_norm.xyz":      true,
		"prompt.txt":            true,
		"mapping.json":          true,
		"report.md":             true,
	}
	if !allowed[name] {
		return "", fmt.Errorf("unknown file")
	}
	job, err := s.GetJob(id)
	if err != nil || job.Status != StatusDone {
		return "", fmt.Errorf("job artifacts are unavailable")
	}
	path := filepath.Join(s.cfg.DataDir, id, name)
	if _, err := os.Stat(path); err != nil {
		return "", err
	}
	return path, nil
}

func (s *Service) validatePair(reactant, product []byte) error {
	if int64(len(reactant)) > s.cfg.MaxUploadBytes || int64(len(product)) > s.cfg.MaxUploadBytes {
		return fmt.Errorf("file too large")
	}
	if err := validateXYZAtomCount(reactant, s.cfg.MaxAtoms); err != nil {
		return err
	}
	return validateXYZAtomCount(product, s.cfg.MaxAtoms)
}

func (s *Service) runMap(id string, reactant, product []byte, model, apiKey string) {
	body := &bytes.Buffer{}
	w := multipart.NewWriter(body)
	_ = writeFileField(w, "reactant", "reactant.xyz", reactant)
	_ = writeFileField(w, "product", "product.xyz", product)
	if model != "" {
		_ = w.WriteField("model", model)
	}
	if apiKey != "" {
		_ = w.WriteField("api_key", apiKey)
	}
	_ = w.Close()
	s.finishWorkerCall(id, "/map", body, w.FormDataContentType(), []string{
		"reactant_original.xyz", "product_original.xyz",
		"reactant_mapped.xyz", "product_mapped.xyz", "mapping.json", "report.md",
	})
}

func (s *Service) runNormalize(id string, reactant, product []byte) {
	body := &bytes.Buffer{}
	w := multipart.NewWriter(body)
	_ = writeFileField(w, "reactant", "reactant.xyz", reactant)
	_ = writeFileField(w, "product", "product.xyz", product)
	_ = w.Close()
	s.finishWorkerCall(id, "/normalize", body, w.FormDataContentType(), []string{
		"reactant_norm.xyz", "product_norm.xyz", "prompt.txt", "report.md",
	})
}

func (s *Service) runFromMapping(id string, reactant, product, mapping, preferred []byte) {
	body := &bytes.Buffer{}
	w := multipart.NewWriter(body)
	_ = writeFileField(w, "reactant", "reactant_mapped.xyz", reactant)
	_ = writeFileField(w, "product", "product_mapped.xyz", product)
	_ = writeFileField(w, "mapping", "mapping.json", mapping)
	route := "/from-mapping"
	if preferred != nil {
		route = "/select-candidate"
		_ = w.WriteField("preferred", string(preferred))
	}
	_ = w.Close()
	s.finishWorkerCall(id, route, body, w.FormDataContentType(), []string{
		"reactant_original.xyz", "product_original.xyz",
		"reactant_mapped.xyz", "product_mapped.xyz", "mapping.json", "report.md",
	})
}

func (s *Service) CancelJob(id string) error {
	s.activeMu.Lock()
	defer s.activeMu.Unlock()
	cancel, ok := s.active[id]
	if !ok {
		return fmt.Errorf("job is not running")
	}
	cancel()
	return nil
}

func (s *Service) finishWorkerCall(id, path string, body *bytes.Buffer, contentType string, files []string) {
	ctx, cancel := context.WithCancel(context.Background())
	s.activeMu.Lock()
	s.active[id] = cancel
	s.activeMu.Unlock()
	_ = s.update(id, StatusRunning, "chem-worker", "")

	err := s.callWorker(ctx, id, path, body, contentType, files)
	s.activeMu.Lock()
	defer s.activeMu.Unlock()
	delete(s.active, id)
	switch {
	case ctx.Err() != nil:
		_ = s.update(id, StatusCancelled, "cancelled", "")
	case err != nil:
		_ = s.update(id, StatusFailed, "error", err.Error())
	default:
		_ = s.update(id, StatusDone, "done", "")
	}
	cancel()
}

func (s *Service) callWorker(ctx context.Context, id, path string, body *bytes.Buffer, contentType string, files []string) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, strings.TrimRight(s.cfg.ChemWorkerURL, "/")+path, body)
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", contentType)
	resp, err := s.client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	respBody, err := io.ReadAll(resp.Body)
	if err != nil {
		return err
	}
	if resp.StatusCode >= 300 {
		return fmt.Errorf("chem-worker %s: %s", resp.Status, respBody)
	}

	var mapped struct {
		JobID string `json:"job_id"`
	}
	if err := json.Unmarshal(respBody, &mapped); err != nil {
		return err
	}

	for _, name := range files {
		dest := filepath.Join(s.cfg.DataDir, id, name)
		if err := s.fetchWorkerFile(ctx, mapped.JobID, name, dest); err != nil {
			return err
		}
		if s.store != nil && s.store.enabled() {
			if err := s.store.putFile(ctx, id, name, dest); err != nil {
				return fmt.Errorf("minio upload: %w", err)
			}
		}
	}
	return nil
}

func (s *Service) fetchWorkerFile(ctx context.Context, workerJobID, name, dest string) error {
	url := fmt.Sprintf("%s/jobs/%s/files/%s", strings.TrimRight(s.cfg.ChemWorkerURL, "/"), workerJobID, name)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	resp, err := s.client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		b, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("fetch %s: %s", name, string(b))
	}
	f, err := os.Create(dest)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = io.Copy(f, resp.Body)
	return err
}

func writeFileField(w *multipart.Writer, field, filename string, data []byte) error {
	part, err := w.CreateFormFile(field, filename)
	if err != nil {
		return err
	}
	_, err = part.Write(data)
	return err
}

func validateXYZAtomCount(data []byte, maxAtoms int) error {
	lines := bytes.Split(data, []byte("\n"))
	if len(lines) == 0 {
		return fmt.Errorf("empty xyz")
	}
	var n int
	if _, err := fmt.Sscanf(strings.TrimSpace(strings.TrimPrefix(string(lines[0]), "\ufeff")), "%d", &n); err != nil {
		return fmt.Errorf("invalid xyz atom count")
	}
	if n < 1 {
		return fmt.Errorf("atom count must be positive")
	}
	if n > maxAtoms {
		return fmt.Errorf("atom limit is %d", maxAtoms)
	}
	return nil
}

func (s *Service) saveJob(job *Job) error {
	s.mu.Lock()
	s.memory[job.ID] = job
	s.mu.Unlock()
	if s.rdb == nil {
		return nil
	}
	b, err := json.Marshal(job)
	if err != nil {
		return err
	}
	return s.rdb.Set(context.Background(), "job:"+job.ID, b, 24*time.Hour).Err()
}

func (s *Service) loadJob(id string) (*Job, error) {
	if s.rdb != nil {
		b, err := s.rdb.Get(context.Background(), "job:"+id).Bytes()
		if err == nil {
			var job Job
			if err := json.Unmarshal(b, &job); err == nil {
				return &job, nil
			}
		}
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	job, ok := s.memory[id]
	if !ok {
		return nil, fmt.Errorf("not found")
	}
	cp := *job
	return &cp, nil
}

func (s *Service) update(id string, status Status, step, errMsg string) error {
	job, err := s.loadJob(id)
	if err != nil {
		job = &Job{ID: id, CreatedAt: time.Now().UTC()}
	}
	job.Status = status
	job.Step = step
	job.Error = errMsg
	return s.saveJob(job)
}
