package api

import (
	"io"
	"net/http"
	"strconv"

	"github.com/gin-gonic/gin"
	"github.com/mitrichev/atomapper/backend/internal/jobs"
)

func NewRouter(svc *jobs.Service) *gin.Engine {
	r := gin.Default()
	r.GET("/health", func(c *gin.Context) {
		c.JSON(http.StatusOK, gin.H{"ok": true})
	})

	r.GET("/api/llm", func(c *gin.Context) {
		c.JSON(http.StatusOK, gin.H{"api_key_required": true})
	})

	r.POST("/api/jobs", func(c *gin.Context) {
		reactant, product, model, ok := readXYZPair(c)
		if !ok {
			return
		}
		job, err := svc.CreateMapJob(reactant, product, model, c.PostForm("api_key"))
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		c.JSON(http.StatusAccepted, gin.H{"job_id": job.ID})
	})

	r.POST("/api/jobs/normalize", func(c *gin.Context) {
		reactant, product, _, ok := readXYZPair(c)
		if !ok {
			return
		}
		job, err := svc.CreateNormalizeJob(reactant, product)
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		c.JSON(http.StatusAccepted, gin.H{"job_id": job.ID})
	})

	r.POST("/api/jobs/from-mapping", func(c *gin.Context) {
		c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 7_000_000)
		reactant, product, _, ok := readXYZPair(c)
		if !ok {
			return
		}
		if len(c.Request.MultipartForm.Value) != 0 {
			c.JSON(http.StatusBadRequest, gin.H{"error": "upload only mapping.json, reactant_mapped.xyz and product_mapped.xyz"})
			return
		}
		mappingFile, err := c.FormFile("mapping")
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": "mapping required"})
			return
		}
		file, err := mappingFile.Open()
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		defer file.Close()
		mapping, err := io.ReadAll(file)
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		job, err := svc.CreateFromMappingJob(reactant, product, mapping)
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		c.JSON(http.StatusAccepted, gin.H{"job_id": job.ID})
	})

	r.POST("/api/jobs/:id/cancel", func(c *gin.Context) {
		if err := svc.CancelJob(c.Param("id")); err != nil {
			c.JSON(http.StatusConflict, gin.H{"error": err.Error()})
			return
		}
		c.Status(http.StatusAccepted)
	})

	r.POST("/api/jobs/:id/candidates/:index", func(c *gin.Context) {
		index, err := strconv.Atoi(c.Param("index"))
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": "invalid candidate index"})
			return
		}
		job, err := svc.SelectCandidate(c.Param("id"), index)
		if err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		c.JSON(http.StatusAccepted, gin.H{"job_id": job.ID})
	})

	r.GET("/api/jobs/:id", func(c *gin.Context) {
		job, err := svc.GetJob(c.Param("id"))
		if err != nil {
			c.JSON(http.StatusNotFound, gin.H{"error": "not found"})
			return
		}
		c.JSON(http.StatusOK, job)
	})

	r.GET("/api/jobs/:id/files/:name", func(c *gin.Context) {
		path, err := svc.OpenFile(c.Param("id"), c.Param("name"))
		if err != nil {
			c.JSON(http.StatusNotFound, gin.H{"error": err.Error()})
			return
		}
		c.File(path)
	})

	return r
}

func readXYZPair(c *gin.Context) (reactant, product []byte, model string, ok bool) {
	reactantFile, err := c.FormFile("reactant")
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "reactant required"})
		return nil, nil, "", false
	}
	productFile, err := c.FormFile("product")
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": "product required"})
		return nil, nil, "", false
	}
	rf, err := reactantFile.Open()
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
		return nil, nil, "", false
	}
	defer rf.Close()
	pf, err := productFile.Open()
	if err != nil {
		c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
		return nil, nil, "", false
	}
	defer pf.Close()
	reactant, _ = io.ReadAll(rf)
	product, _ = io.ReadAll(pf)
	model = c.PostForm("model")
	return reactant, product, model, true
}
