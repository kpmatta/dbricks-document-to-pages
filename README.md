# dbricks-document-to-pages

A Flask app that browses documents in Databricks Unity Catalog volumes and creates one Discover page per document.

The app supports PDF, Word (`.doc`, `.docx`), PowerPoint (`.ppt`, `.pptx`), and images (`.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`). It can create pages as drafts or publish them immediately. For PDFs, select all pages or a single page or contiguous range; other formats are converted in full.

## Features

- Browse Unity Catalog volumes and folders
- Select one document at a time
- See the page count of a PDF and select all pages, one page, or a range
- Parse documents with `ai-parse-document`
- Preserve parsed text in document order without AI-generated summaries
- Format supported formulas as bold inline text and tables as Markdown
- Support PDFs larger than 100 pages
- Create Discover pages as drafts or publish them
- Optionally overwrite a matching page after confirmation
- Fall back to the app service principal when a user token lacks a required scope

## How it works

1. The frontend loads available volumes and Discover domains.
2. The user selects one document and a destination domain.
3. For PDFs, the backend reads the page count and parses the selected pages. Other documents are parsed in full from their `/Volumes/...` path.
4. The backend formats the parser's elements as a Markdown body without generating a summary. The page name comes from the editable filename-based suggestion; description and synonyms are left empty.
5. The backend posts the page to the Databricks Knowledge API.
6. The frontend shows a link or a permission/error message for each result.

PDF selections longer than 100 pages are processed in 50-page chunks with page creation deferred. The app creates one merged page only if every chunk succeeds. Other formats are parsed as a whole and cannot be chunked; documents exceeding the parser's limit fail without creating a page.

Parsing is not a pixel-perfect copy: OCR and reading order can be inaccurate, so review the result against the source. Figures and signatures cannot be reproduced in the text page, including images and charts embedded in presentations. The conversion stops without creating a page when it encounters those elements, unsupported formulas, or unsupported table layouts.

Underlined text is made bold. For PDFs, the app attempts to recover editable bold formulas, scripts, stacked fractions, and two-case expressions from embedded text and drawing positions when these can be matched to the parser output. Other formats do not have this position-based recovery. Reconstruction is conservative and does not guarantee correctness; complex layouts and OCR errors can still be wrong.

The app also attempts to recover unreadable parser characters from uniquely matching embedded PDF text. Conversion proceeds automatically; the activity log warns about remaining unreadable characters and potentially inaccurate mathematical notation. Check the created page against the PDF. The local preview supports `<sub>` and `<sup>`, but their rendering in Discover Pages has not been verified.

## Project structure

```text
app.py                 Flask backend and Databricks API integration
pdf_format.py          Source-preserving document formatting
static/index.html      Page layout
static/app.js          Frontend browsing and conversion flow
static/style.css       Styles
pyproject.toml         uv project and dependency configuration
uv.lock                Locked dependency versions
requirements.txt       Pip-compatible dependency list
.env.example           Local OAuth settings template
app.yaml               Databricks Apps startup command
gunicorn.conf.py       Databricks Apps server configuration
```

## APIs and permissions

The app uses Databricks REST APIs for:

- Unity Catalog volume discovery
- SQL Warehouse queries
- Volume directory browsing
- Discover domain listing
- Document parsing
- Discover page creation

The identity running the app needs:

- Read access to the source Unity Catalog volumes
- Access to a SQL warehouse
- Permission to use the AI functions
- Permission to view the destination Discover domain
- Manage Pages permission on the destination domain for the identity creating pages

For local OAuth, your signed-in user needs these permissions. In Databricks Apps, some calls may fall back to the app service principal.

## Run locally

### 1. Install uv

Install uv once on macOS:

```bash
brew install uv
```

Or use the standalone installer:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Verify the installation:

```bash
uv --version
```

From the project directory, create the local environment and install the locked dependencies:

```bash
uv sync
```

`uv sync` creates `.venv` and installs the dependencies recorded in `uv.lock`.

### 2. Sign in with Databricks OAuth

Install the [Databricks CLI](https://docs.databricks.com/aws/en/dev-tools/cli/install) (version 1.0 or later). On macOS with Homebrew:

```bash
brew tap databricks/tap
brew install databricks
```

Log in using your workspace URL and a profile name of your choice. Complete the browser sign-in:

```bash
databricks auth login --host https://your-workspace.cloud.databricks.com --profile my-workspace
```

Replace the URL and profile name with your own. The app reads the workspace and refreshable OAuth credentials from the selected CLI profile; no client ID or secret is needed.

### 3. Configure the local environment

If you don't already have a `.env` file, create one from the template:

```bash
cp .env.example .env
```

Set `DATABRICKS_CONFIG_PROFILE` in `.env` to the profile you used to sign in, and keep `PDF_TO_GENIE_LOCAL_OAUTH=1`. The `.env` file is gitignored. Existing shell environment variables take precedence over values in the file. Unset conflicting variables such as `DATABRICKS_HOST`, `DATABRICKS_URL`, `DATABRICKS_TOKEN`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`, or `DATABRICKS_APP_URL` before starting locally.

### 4. Start the app

```bash
uv run app.py
```

The app listens at:

```text
http://127.0.0.1:8000
```

Open that URL in a browser.
Restart the app after changing `.env`.

## Local authentication behavior

Databricks Apps normally forward a user token and may fall back to the app service principal. Local OAuth mode instead uses the selected CLI profile for all API calls, with no service-principal fallback. The SDK refreshes credentials through the CLI; if the login expires, repeat the login command.

Local mode uses your credentials for requests to the local app and does not authenticate browser users. Keep it bound to `127.0.0.1` and do not expose it to other users or networks. The Databricks Apps startup self-test is skipped in this mode.

## Run as a Databricks App

Deploy this project as source code to a Databricks App using the [Databricks Apps deployment guide](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/deploy). The platform installs `requirements.txt` and starts Gunicorn using `app.yaml`; it does not load the local `.env` file or need `uv` or a local CLI profile. Do not upload `.env` when deploying.

Do not set `PDF_TO_GENIE_LOCAL_OAUTH` for the deployed app. Databricks supplies the workspace host, app service-principal credentials, and signed-in user tokens. Configure the app's user authorization scopes and grant the app identity the required permissions for any service-principal fallback.

The optional service-principal self-test is disabled by default so it does not delay app startup. Setting `PDF_TO_GENIE_BOOT_SELFTEST=1` in the Databricks App enables it. It attempts to create and delete temporary draft and published pages in the hard-coded General and Finance domains; a failed deletion can leave a temporary page behind. Check the app logs for failures.

## Using the app

1. Open the app.
2. Choose a Unity Catalog volume.
3. Browse folders and choose one supported document from the dropdown. Selecting another replaces it.
4. For PDFs, wait for the total page count. Leave the page range blank for all pages, or enter a page such as `1` or an inclusive range such as `1-10`. Other documents are converted in full.
5. Choose a Discover domain and edit the page name suggested from the filename if needed.
6. Leave **Publish on create** off to create drafts.
7. Optionally enable **Overwrite matching page**, then select **Create Page**.
8. Review the progress log and created page link.

By default, the app creates exactly one page per document.
On wider screens, Source and Destination appear side by side at equal size, with Activity & Review below. Drag the divider between Source and Destination, or focus it and use the arrow keys, to adjust their widths. On narrow screens the panels stack. Controls remain visible and become available as their prerequisites are selected.

Use **Cancel** while conversion is running to stop the workflow before page creation or overwrite. A Databricks request already in progress may continue processing after cancellation. Once the final create or overwrite request starts, cancellation is unavailable.

With overwrite enabled, the app checks for a case-insensitive name match in the selected domain. A single match requires confirmation; its body, description, and synonyms are replaced while its existing draft or published status and owner are preserved. If there is no match, a new page is created using the publish setting. Multiple matches stop the operation so they can be resolved first. Page listing requires domain administration (or account-level Manage Discover); if access is denied, overwrite stops rather than creating a duplicate.

The app checks for changes again immediately before writing, but the Pages API does not expose a documented conditional update, so it cannot prevent a concurrent edit in the brief interval between that check and the update.

## API endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/` | Serve the frontend |
| `GET` | `/api/volumes` | List accessible Unity Catalog volumes |
| `GET` | `/api/browse?path=/Volumes/...` | Browse folders and supported documents |
| `GET` | `/api/pdf-info?file_path=/Volumes/...` | Read the PDF page count |
| `GET` | `/api/domains` | List Discover domains |
| `POST` | `/api/page-match` | Check for a matching page before confirmation |
| `POST` | `/api/convert` | Parse and extract a document |
| `POST` | `/api/create-page` | Create or update the extracted page |

## Configuration

The Databricks Apps startup command is defined in [app.yaml](app.yaml):

```yaml
command:
  - gunicorn
  - --config
  - gunicorn.conf.py
  - app:app
```

Gunicorn binds to `DATABRICKS_APP_PORT` (or port 8000 by default). Local `uv run app.py` continues to use Flask on `127.0.0.1:8000`.

Required runtime variables for local CLI OAuth:

- `DATABRICKS_CONFIG_PROFILE`: the profile used for `databricks auth login`
- `PDF_TO_GENIE_LOCAL_OAUTH=1`: explicitly enable local OAuth mode

## Troubleshooting

### "Sign in is required"

In a Databricks App deployment, confirm user authentication is enabled. Locally, check the selected profile and rerun `databricks auth login` if needed.

### No volumes are shown

Check that:

- A SQL warehouse is available.
- The running identity can query `system.information_schema.volumes`.
- The identity has read access to the expected Unity Catalog volumes.

### No domains are shown

The running identity may not have permission to list domains. The app can fall back to its known General and Finance domains, but their IDs and page permissions may not exist or be accessible in every workspace.

### Page creation returns Manage Pages permissions

Grant the identity creating pages **Manage Pages** permission on the destination Discover domain: your signed-in user for local OAuth, or the app service principal if the deployed app falls back to it.

In Databricks Discover:

1. Open **Manage Domains**.
2. Open the destination domain.
3. Open **Permissions**.
4. Grant Manage Pages to that identity.

### Document parsing fails

Verify that:

- The document exists below `/Volumes/` and uses a supported format.
- The running identity has read access to the file.
- The volume is in the workspace in the selected CLI profile.
- The identity has permission to use the AI functions.

PDF page count lookup downloads the file temporarily to the app process and requires Files API read access. PDFs over 100 MB and password-protected PDFs are not supported. Large PDF selections are processed in 50-page chunks; if a chunk fails, no page is created. Other document formats are subject to the parser's size and page limits.
