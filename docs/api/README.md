# API Reference Documentation

This directory contains detailed API reference documentation for the HNF1B Database backend services.

## Available Documentation

### Variant Annotation API
**File:** [variant-annotation.md](variant-annotation.md)

Check, annotate and convert variant notations with Ensembl. The endpoints are public.

- `POST /api/v2/variants/validate` - Check a notation
- `POST /api/v2/variants/annotate?variant=` - Consequence, CADD score, gnomAD frequency
- `POST /api/v2/variants/recode?variant=` - Convert between HGVS, VCF, SPDI and rsID
- `POST /api/v2/variants/recode/batch` - Convert up to 200 variants
- `GET /api/v2/variants/suggest/{text}` - Examples and format hints

---

### Variant Search API
**File:** [VARIANT_SEARCH.md](VARIANT_SEARCH.md)

Search and filter variants across all published individuals.

**Endpoint:**
- `GET /api/v2/phenopackets/aggregate/all-variants` - Search and filter variants

**Features:**
- 8 search fields (HGVS, coordinates, type, classification, etc.)
- Offset pagination and sorting

---

## Interactive API Documentation

When the backend server is running, you can access interactive API documentation:

### Swagger UI (Recommended)
```
http://localhost:8000/api/v2/docs
```
- Try out API endpoints directly from the browser
- See request/response schemas
- Test authentication with JWT tokens
- View comprehensive OpenAPI documentation

### ReDoc (Alternative)
```
http://localhost:8000/api/v2/redoc
```
- Clean, organized API reference
- Better for reading and understanding API structure
- Export OpenAPI spec for tooling

---

## Quick Start

### 1. Start the Backend Server
```bash
# From project root
make hybrid-up    # Start PostgreSQL + Redis
make backend      # Start backend server

# Or from backend directory
cd backend
uv run uvicorn app.main:app --reload
```

### 2. Get Authentication Token
```bash
curl -X POST http://localhost:8000/api/v2/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "your-password"}'

# Save the token
export TOKEN="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
```

### 3. Test Variant Annotation
These endpoints need no token.

```bash
# Check a notation
curl -X POST http://localhost:8000/api/v2/variants/validate \
  -H "Content-Type: application/json" \
  -d '{"notation": "NM_000458.4:c.544+1G>A"}'

# Annotate with VEP
curl -G -X POST http://localhost:8000/api/v2/variants/annotate \
  --data-urlencode "variant=NM_000458.4:c.544+1G>A"
```

---

## Related Documentation

- **User Guide:** [../user-guide/variant-annotation.md](../user-guide/variant-annotation.md) - Practical workflows and examples
- **Backend README:** [../../backend/README.md](../../backend/README.md) - Backend setup and architecture

---

## API Design Principles

### RESTful Design
- Resource-oriented URLs
- Standard HTTP methods (GET, POST, PUT, DELETE)
- JSON request/response bodies
- Proper HTTP status codes

### Authentication
- Published data is public; curation and administration need a JWT bearer token
- Access tokens expire after 30 minutes, and a refresh token in an `HttpOnly`
  cookie renews them (see [ADR 0002](../adr/0002-cookie-refresh-and-memory-access-token.md))

### Error Handling
- Consistent error response format
- Descriptive error messages
- Appropriate HTTP status codes
- Suggestions for invalid input

### Performance
- Redis cache for Ensembl answers
- Rate limiting per client (5 requests per second) and towards external APIs
- JSONB GIN indexes for fast search
- Async operations throughout

### Standards Compliance
- GA4GH Phenopackets v2
- GA4GH VRS 2.0
- HGVS nomenclature
- VCF specification
- OpenAPI 3.0

---

## Contributing

When adding new API endpoints, please:

1. **Write OpenAPI documentation** with comprehensive descriptions and examples
2. **Create API reference documentation** in this directory
3. **Add user guide examples** in `../user-guide/`
4. **Update this README** with links to new documentation
5. **Write tests** with >90% coverage
6. **Follow naming conventions** (RESTful URLs, consistent response formats)

---

## Support

- **GitHub Issues:** [hnf1b-db/issues](https://github.com/berntpopp/hnf1b-db/issues)
- **Tag:** `api-documentation`
