# RealBench

RealBench measures how language models handle everyday business work. The CRONUS test company combines ERP records, an independent PostgreSQL warehouse and quality system, and an English document corpus. Run the same tasks against small local models and cloud models to compare repeatability and inspect where each model succeeds or fails. Three passes make one stable case. Results apply to these synthetic English tasks and the selected judge.

## Start

Install Docker with Compose v2.24 or newer. From a terminal run:

```sh
git clone https://github.com/Promptpeak-ai/Realbench.git
cd Realbench
docker compose up --build
```

Open [http://localhost:8080](http://localhost:8080). Compose starts the web app, benchmark worker, PostgreSQL, the bundled wiki workflow, and Ollama. SQLite stores jobs, attempts, and reports across container restarts. Completed and interrupted runs remain visible in Run history. The default installation runs Email reply, Wiki-Ingest, Wiki-Retrieve and Direct SQL. An upgrade that retires a scoring version leaves unfinished runs from that version interrupted and keeps their recorded evidence and verdicts. Compose binds the interface to loopback by default.

## Try one consulting question

Can a model reply to a customer without turning a proposed delivery date into a promise? Select **Email reply**, run your candidate, then repeat with another model using the same judge. Open a case to read the email thread, draft and verdict. Compare stable cases across models. Try **Direct SQL** on its own when the decision concerns warehouse reporting. Each workflow gets its own result.

## Run a model

1. Open **Integrations** and enter the keys or tokens you want to use. Stored values are never sent back to the browser. The Docker volume contains the secrets database with restrictive file permissions. It is not encrypted at rest. Administrators may instead set credentials via environment variables from [.env.example](.env.example). Environment values take precedence. Run this as a trusted single-user application.
2. Under **New run**, select a provider and model for the candidate and for the judge. To reuse a judge across runs, save it under **Settings → Default judge**. Model lists are newest first using provider catalog dates or known local release dates. Undated entries appear last. The judge scores meaning and supporting evidence against the fixture, so semantically equivalent phrasing is accepted. A failed or invalid judge response is reported separately from an incorrect candidate answer.
3. Under **Choose test areas**, select the areas you want to compare. For a first run choose **Email reply**. RealBench runs 20 cases per selected area and three attempts per case, up to four attempts concurrently by default. Change the limit with `REALBENCH_PARALLELISM` in `.env` (1–32). Watch **Live progress**, then open or download the Markdown report. Compare the latest run per candidate using the same selected areas, dataset, judge configuration and scoring version under **Compare models**. Stable rates use all planned cases. The scored count identifies coverage when infrastructure or judge errors leave cases unresolved.
4. For local models use **Install local model** in Integrations and then choose the same model identifier under **New run**. Model weights are downloaded on demand into the Compose volume. The bundled Ollama endpoint is the default. Set `LOCAL_BASE_URL` only to use a different OpenAI-compatible endpoint reachable from the worker. Use `LOCAL_API_KEY` if required. OpenRouter automatically routes the selected model. Tool cases require a tool-capable endpoint and show as blocked when none is available. The report lists the upstream inference providers actually used. Set `OPENROUTER_UPSTREAM` only when you want to pin an endpoint for a controlled comparison. Provider credentials can be entered in the UI.

Open an attempt under **Test cases** in Live progress or the report to compare expected and actual answers. The attempt shows its current phase, the first candidate request, source IDs, tool calls, the Observer prompt with the evidence it received, and the verdict with its rationale. Each attempt has its own link.

### Validate an Observer model

Use a current judge model that has passed the acceptance check and record its full identifier when sharing scores. The prepared expectations are reused across candidate models evaluated with the same judge. The current review checks the complete result and its sources for factual regressions, internally contradictory answers, and changes of business status. Equivalent wording and representations can pass. Scores apply to the selected candidate, judge, data, and scoring version.

To check the judge before using it for a release or comparison, the opt-in acceptance check uses 46 labeled results covering all seven areas outside the regular run plan. It tests correct paraphrases and deliberately introduced business errors. It makes paid OpenAI calls. Install the project requirements and provide an OpenAI API key through the environment:

```sh
PYTHONPATH=. python3 tests/observer_controls.py gpt-6.2-sol
```

The check exits with a failure if the judge disagrees with a known verdict. Use the same judge and scoring version across candidates in a comparison.

## Email replies

The candidate drafts a customer reply from the correspondence available at that point. Ten cases contain a confirmed dispatch reply. Ten stop at the provisional customer request. The judge checks the date, unsupported commitments and whether the reply presents a proposed date as confirmed. No mail account is needed and the drafts stay inside the benchmark.

## Business Central MCP (experimental)

Business Central is optional. The published integration test uses a synthetic MCP service. Validate the tools and fixture records in your own sandbox before interpreting an ERP score. The ERP and cross-system areas appear in the run plan when Business Central is enabled and has a URL and a read-only tool allowlist. Enable it and provide a Streamable HTTP MCP URL, a comma-separated allowlist of its read-only tool names, and a bearer token if the server requires one. Use **Check saved connection** to initialize MCP and confirm the advertised tool names and input schemas. The app does not write to the MCP server or perform interactive OAuth. Use a valid bearer token or an authenticated MCP gateway when needed.

| Capability the cases expect | Tool behavior |
| --- | --- |
| Find and read a sales invoice | Look up or filter by invoice number and return its number, order reference, currency, and net amount excluding tax. |
| Find or read a sales order | Resolve an order number and return its order identity. A linked invoice should be discoverable through its order reference. |
| Read sales lines if header and lines are separate | Return order/invoice line detail including item, quantity, and net amount. |

Tool names depend on the MCP server. The UI accepts exact names from its `tools/list` response, and the runner exposes only the allowlisted tools and their live schemas. Expose read-only tools for a dedicated sandbox company and scope the credential to that company. The real MCP source must contain the same fixture references and amounts used by the benchmark. [Business Central fixture records](data/business-central.json) are canonical data, not a loader for a specific tenant: seed matching items/customers and amount-bearing ERP documents using your sandbox's configuration packages or supported API, maintaining the fixture invoice and order references. Verify one known invoice (`RE-3051`, `CR-1042`, EUR 800 net) via MCP before a live benchmark. RealBench does not import, post or modify Business Central records.

## SQL, NVIDIA Auto Ontology and LLM Wiki

The direct SQL area uses a separate warehouse database and a read-only role with a query timeout. Enable the optional ontology stack with `docker compose -f compose.yaml -f compose.ontology.yaml up --build`. NVIDIA Auto Ontology 1.3.0 runs with a pgvector catalog and an isolated compiler service. In every live run with the ontology area enabled, the compiler extracts the same CRONUS warehouse schema into a fresh temporary catalog, then uses the **candidate model** to build the ontology. The fixed local embedding model keeps that part of the comparison constant. RealBench downloads the embedding model on first use; **Prepare embedding model** in Integrations can do that ahead of time.

RealBench records build time, candidate calls, schema validation errors, glossary terms, and coverage of column mappings and expected relationships needed by the test. The answer score measures the complete ontology-assisted workflow. Mapping and relationship coverage are separate diagnostics. The answer phase uses the resulting immutable glossary and the same SQL connection as the direct baseline. The report links to the candidate's JSON ontology snapshot. An unavailable compiler or provider is recorded as a blocker. The build budget defaults to 45 minutes and can be set with `REALBENCH_ONTOLOGY_TIMEOUT_SECONDS` in `.env`. CPU-only ontology builds can take considerably longer than individual answer cases. See the [upstream NVIDIA release and license](https://github.com/NVIDIA/auto-ontology/tree/v1.3.0).

Each Wiki-Ingest attempt submits one incoming document to the candidate. The runner commits the candidate's Markdown to an isolated, versioned wiki page. Each Wiki-Retrieve attempt answers one question against the fixed wiki with a deterministic search tool. Ingest and Retrieve give separate scores. The wiki is implemented inside RealBench.

Tool-based cases use the candidate endpoint’s native function calling for Wiki, SQL, and enabled integrations. Direct OpenAI tool conversations use the Responses API. OpenRouter and the OpenAI-compatible local endpoint use Chat Completions. Anthropic uses the Messages API. Choose a model and endpoint that support tool calling. RealBench records the actual calls and sends their results back to the model. Text in a final answer does not execute a tool.

The Observer prepares an expected business outcome from the case's reference facts and source data before the candidate runs. RealBench saves it and reuses it whenever the same versioned case and source data are run again, regardless of the candidate model. The runner queues every executed attempt for a separate Observer v8 comparison against that saved outcome. A tool-based pass also requires a successful call to each required tool and a supporting record identifier in the final answer that occurs in the tool results. The attempt shows the final reason and the original Observer response. The attempt view exposes four expandable stages with the case analysis, expected result, observed execution and comparison with a reason. The Observer uses a single service instance with its own parallel workers. Older runs can still be inspected under their original scoring version.

The corpus includes 50 synthetic English email threads alongside SOPs, incident tickets, signed receipts and other records. The email cases use a customer request with a provisional arrival date and a dispatch reply that confirms a different date. Browse the originals and headers under **Test data → Wiki documents**.

## Data and design

- [Warehouse schema and rows](data/warehouse.json), [ERP fixtures](data/business-central.json), [source documents](data/documents.json), [fixed wiki pages](data/wiki-pages.json), [questions and reference answers](data/cases-and-reference-answers.json).
- Regenerate the exports with `python -m realbench.export`. The built-in corpus is deterministic and contains synthetic records only. Use separate held-out cases for external claims about model quality; the committed references are public benchmark material, not a blind test set.
- [Design boards](docs/mockups/README.md) include all four original review images. The English interface is implemented in [web](web).
- Per-attempt reports retain tool traces, source IDs, observed answers, elapsed time, token usage when available, and the judge verdict with its rationale. The report sums candidate API cost for the answer attempts only when every recorded candidate call supplies a cost. Judge and ontology build costs are outside this figure. Hardware and local energy measurements are not collected in this version.

## License

The RealBench source code and synthetic CRONUS test data are distributed under the [MIT License](LICENSE). The bundled Bricolage Grotesque font uses the [SIL Open Font License](web/fonts/OFL-BricolageGrotesque.txt). Third-party container images, NVIDIA Auto Ontology and downloaded model weights retain their upstream terms.
