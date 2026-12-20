# A Layered Guide to Governed Data and AI in Databricks

*How Unity Catalog, business semantics, and Genie connect trusted data to useful answers*

![A person in an office looking at five interconnected visual layers representing data, semantics, organization, consumption, and AI.](images/databricks-layers/article-cover-office.png)

*An illustrative view of governed data and AI layers.*

Data becomes more useful when people and AI can understand what it means, find the right sources, and use consistent definitions. This article shows how Databricks connects governed data, business context, and consumption experiences to support that goal.

Consider two teams reporting revenue per customer from the same transaction table. One counts only customers with transactions; the other counts every registered customer. Both calculations can be valid, but without a shared definition, their results are easy to misinterpret.

To explain how the pieces fit together, the article uses five conceptual layers: data, semantics, organization, consumption, and AI. These are explanatory groupings, not a strict stack or an official deployment blueprint. Data engineering, orchestration, governance architecture, compute, networking, and cloud infrastructure are outside its scope; access controls remain important across the layers.

Each diagram includes selected connections to other layers. Layer boxes are conceptual groupings, not object-containment boundaries; the Unity Catalog object hierarchy is shown explicitly where relevant. Dashed arrows show contextual, optional, or configuration-dependent links. Start with the overview, then use the individual diagrams to explore the groups.

## A Layered Model for Databricks Data and AI

![Layered model for Databricks data and AI, showing selected relationships, including Genie One using installed shared skills and Genie Code using an industry builder skill.](images/databricks-layers/00-architecture.png)

**Reading the diagrams:** The overview shows selected relationships between objects; the detailed diagrams provide additional examples. A Page has exactly one parent: either a domain or a subdomain. Query and skill-access arrows point from a consuming tool toward its source. The Genie Code skill connection represents the documented Genie for Industries builder; it does not imply that every Unity Catalog skill is automatically available in Genie Code. Genie Agents can also retrieve content from supported files in attached volumes. The ontology connections distinguish modeled knowledge from learned knowledge.

**The five layers at a glance:**

- **Data:** Catalogs and schemas organize data assets and shared skills.
- **Semantic:** Metric views define measures; wikis document individual assets.
- **Organization:** Domains and Pages organize and describe business knowledge.
- **Consumption:** Genie Agents, dashboards, and notebooks help people use data.
- **AI:** Genie Ontology connects modeled and learned context to Genie experiences.

## 1. The Data Layer: A Governed Foundation

![Data layer: Catalog and Schema organize tables, views, materialized views, volumes, functions, and Unity Gateway Skills.](images/databricks-layers/01-data.png)

At the foundation are data and AI assets. Unity Catalog organizes many schema-level assets into a three-level namespace: **catalog, schema, and object**. A metastore is the top-level Unity Catalog securable that contains catalogs and other metastore-level securables.

A catalog contains schemas, and a schema can contain a range of governed objects. The diagram shows examples; the principal groups include:

- **Tables** hold tabular data such as customer records and transactions. Depending on the use case, tables can be managed, external, or foreign.
- **Views** store a query definition and evaluate it when queried. Dynamic views can also support row- and column-level controls.
- **Materialized views** store query results and refresh them through a schedule or pipeline update.
- **Volumes** provide governed access to non-tabular files, such as PDFs, images, and audio.
- **Unity Catalog functions** package reusable logic.
- **Skills** can be published to Unity Catalog through Unity Gateway, where they are governed and made available to supported agents.

Skills package reusable instructions for tasks such as applying SQL conventions or following an analytical workflow. Unity Gateway Skills are published as Unity Catalog securables (`catalog.schema.skill`). Authorized Genie One users can install shared skills for use in chats, and Genie for Industries provides a Genie Code builder skill as part of its context engines. These connections depend on configuration, permissions, and the relevant previews.

A published skill's access depends on its effective permissions, including grants inherited from its catalog or schema. Its owner or a principal with `MANAGE` can grant users or groups `READ VOLUME` on the skill; recipients also need `USE CATALOG` and `USE SCHEMA` on its parents. Authorized teammates across workspaces attached to the same metastore can access the shared skill without copying it. ([Skill permissions](https://docs.databricks.com/aws/en/ai-gateway/govern-skills#grant-access-to-skills); [privilege inheritance](https://docs.databricks.com/aws/en/data-governance/unity-catalog/access-control/permissions-concepts).)

Live access retrieves the current published version; a downloaded local copy is a snapshot and must be refreshed. ([Using shared skills](https://docs.databricks.com/aws/en/agents/uc-skills/use-uc-skills#use-skills).) For other metastores or accounts, a skill can be shared through OpenSharing or Databricks Marketplace. Personal **My Skills** cannot be shared, so teams should publish shared skills to an accessible schema.

Not every Databricks resource is a schema object: notebooks, dashboards, jobs, and pipelines are workspace-level assets that can work with Unity Catalog objects. The diagrams group these related resources by purpose rather than implying they share one namespace.

Registering a function does not make every Genie experience use it automatically. For example, a Genie Agent must be configured with supported SQL functions before it can call them. ([Genie Agent SQL functions](https://docs.databricks.com/aws/en/genie-agents/tune-quality#example-queries).)

For example, a finance team might place transaction data in a `finance.reporting` catalog and schema. Permissions, ownership, and other Unity Catalog controls help determine who can access and manage the assets. The next question is how to give data consistent business meaning.

## 2. The Semantic Layer: Giving Data Meaning

![Semantic layer: Tables support Metric Views and are documented by Wikis. Genie Agents query Metric Views, which provide modeled knowledge for Genie Ontology.](images/databricks-layers/02-semantics.png)

A column named `revenue` may look straightforward, but different teams can calculate revenue in different ways. A semantic layer makes those definitions explicit.

**Metric views** define measures and dimensions in Unity Catalog. Measures describe calculations, such as total revenue or distinct customers. Dimensions describe the fields people can use to group or filter those measures, such as region, product, or month. ([Metric views](https://docs.databricks.com/aws/en/uc-semantics/metric-views/).)

For example, a team can define average revenue per transacting customer once and query it by region or quarter without recreating the calculation in every dashboard. Unlike a view with a fixed aggregation and grouping, a metric view separates the measure definition from the dimensions used at query time.

Documentation adds another kind of context. A **wiki** can describe an individual table: what its columns mean, where the data comes from, and how it should be used. A wiki is metadata on the asset, not a separate data source. Wikis can also document supported views and metric views. Metric definitions and documentation complement each other—one defines a calculation; the other helps people understand the data. ([Unity Catalog wikis](https://docs.databricks.com/aws/en/uc-semantics/wikis).)

Wikis do not support customer-managed keys. Databricks advises against including personal, regulated, or other sensitive information in wiki descriptions or page bodies. ([Wiki security warning](https://docs.databricks.com/aws/en/uc-semantics/wikis#create-a-wiki).)

These definitions are only useful when people can find them.

## 3. The Organization Layer: Making Knowledge Discoverable

![Organization layer: domains contain subdomains, and either can contain Pages. Pages connect to Genie Agents, dashboards, notebooks, and Genie Ontology.](images/databricks-layers/03-organization.png)

Databricks domains and subdomains organize assets around business areas rather than just technical storage locations.

A company might create a Finance domain with subdomains for Accounting, Treasury, and Financial Planning and Analysis. Domains use governed tags to group assets, so a dataset can be discoverable in a business context without changing where it lives in the catalog.

**Pages** provide governed definitions of business concepts. Each Page belongs to one domain or one subdomain. A Page about quarterly revenue, for example, could explain the term, identify its owner, and link to related metrics, tables, dashboards, notebooks, Genie Agents, or sources. ([Pages](https://docs.databricks.com/aws/en/uc-semantics/pages).)

Published Pages inherit access from their domain or subdomain; permissions are not granted directly on each Page. By default, `MANAGE PAGES` is granted to **All account users** on domains, so curators should review and restrict that grant where appropriate. ([Page permissions](https://docs.databricks.com/aws/en/uc-semantics/pages#permissions).) Pages do not support customer-managed keys, and their data may be replicated globally. Databricks advises against including personal, regulated, or other sensitive information in Page names, descriptions, synonyms, or body text. ([Page security warning](https://docs.databricks.com/aws/en/uc-semantics/pages#create-a-page).)

The distinction is useful:

- **Catalogs and schemas** organize data objects in a technical namespace.
- **Domains and subdomains** help people browse assets by business purpose.
- **Pages** document business concepts and connect them to related assets.

These structures work together rather than replacing one another. A table can remain in its catalog while also being associated with a business domain.

## 4. The Consumption Layer: Turning Data Into Answers

![Consumption layer: Pages link to Genie Agents, dashboards, and notebooks; a subagent attaches to a Genie Agent. Genie Agents query Tables and Metric Views and retrieve files from Volumes; dashboards and notebooks query Tables. Genie Agents contribute learned knowledge to Genie Ontology.](images/databricks-layers/04-consumption.png)

Once data is governed and described, people need ways to use it. Different tools support different styles of work:

- **Genie Agents** let users ask natural-language questions about curated datasets. Analysts configure the agents with data, example SQL, and instructions tailored to business terminology.
- **Genie subagents** are other Genie Agents attached to a parent agent for questions that span domains. A parent uses subagents in Agent mode, including Flash, not Chat mode. For example, a finance agent might use a specialized credit-risk agent. ([Subagent setup and limits](https://docs.databricks.com/aws/en/genie-agents/set-up#subagents).)
- **Dashboards** present metrics and trends through charts and tables.
- **Notebooks** give analysts, engineers, and data scientists an environment for code, exploration, and modeling.

These tools can use tables and, where supported, metric views. A dashboard might track revenue over time, a notebook might investigate an unexpected change, and a Genie Agent might help a business user explore revenue by region.

A Genie Agent can also analyze files in attached, supported Unity Catalog managed volumes. In Agent mode, it retrieves relevant file content and can combine it with structured data in an answer. This capability depends on regional availability, configuration, and the user's permissions. ([Analyze files in volumes](https://docs.databricks.com/aws/en/genie-agents/volumes).)

Teams still need to connect these tools to the intended sources; a shared definition does not automatically make every dashboard or agent use it.

**Connectors** can extend Genie experiences beyond Databricks. Genie One can use account-admin-configured Genie Search for external content or a user's authenticated MCP application connections for live lookup or supported actions. Genie Search stores indexed content and permissions in an admin-selected geo, which can differ from a workspace's geo. ([Genie Search storage and location](https://docs.databricks.com/aws/en/genie/genie-ontology/search-index#storage).) Genie Agents use separately attached MCP tools, configured for the agent and invoked in Agent mode. Each path has its own setup, privileges, and availability requirements. ([Genie One connections](https://docs.databricks.com/aws/en/genie-one/external-sources); [Genie Agent MCP tools](https://docs.databricks.com/aws/en/genie-agents/external-tools).)

## 5. The AI Layer: Connecting Context With Questions

![AI layer: Metric Views and Pages provide modeled knowledge, and Genie Agents contribute learned knowledge to Genie Ontology. Genie One can use installed shared Unity Catalog skills, and Genie Code can use an industry builder skill.](images/databricks-layers/05-ai.png)

The **Genie Ontology** brings business context together for AI experiences such as Genie One and Genie Code.

Databricks describes two categories of knowledge in the ontology:

- **Modeled knowledge** is defined and governed by people. It includes assets such as metric views, domains, and Pages.
- **Learned knowledge** consists of snippets derived from existing assets and usage, including dashboards, SQL queries, metric views, and Genie Agents.

This combination helps AI experiences interpret questions in the context of an organization. For example, a governed Page can explain what a business means by “active customer,” while a metric view can define how that concept is calculated.

When sources conflict, Genie generally treats modeled knowledge as more authoritative than learned knowledge. ([How Genie resolves conflicts](https://docs.databricks.com/aws/en/genie/genie-ontology/#conflicts).)

External knowledge sources can also add learned snippets from supported BI semantic models, such as Power BI. Unlike snippets gated by their Databricks source asset's permissions, snippets from external knowledge sources are available to all users in the account; review the definitions before enabling them. These snippets describe metadata, not table rows; Unity Catalog permissions still govern access to the underlying data. ([External knowledge sources](https://docs.databricks.com/aws/en/genie/genie-ontology/external-knowledge-sources/); [Power BI snippets and data access](https://docs.databricks.com/aws/en/genie/genie-ontology/external-knowledge-sources/power-bi#ontology-snippets-and-data-access).)

**Genie One** provides a business-oriented experience for asking questions and finding shared data assets. **Genie Code** assists technical users with tasks such as writing code and building data workflows. Both can draw on the shared ontology, although their experiences and supported sources differ.

**Skills connect to these experiences in different ways:**

- **Genie One:** Users can install shared Unity Catalog skills. Genie One can load them when relevant, or users can invoke them by name. Sharing and installing them requires both the account-level Enhanced Unity AI Gateway preview and the workspace-level Unity Gateway skills in Genie preview. ([Genie One skills](https://docs.databricks.com/aws/en/genie-one/skills).)
- **Genie Code:** A Genie for Industries context engine includes a shared Unity Catalog builder skill that users enable to build a Genie Agent on their data. Genie Code also supports workspace and user skills stored in workspace folders; this is a separate mechanism and does not establish that arbitrary schema-published skills load automatically. Genie One also lists accessible workspace skills and skills from folders registered in Genie Code, subject to folder permissions. ([Genie Code skills](https://docs.databricks.com/aws/en/genie-code/skills); [workspace skills in Genie One](https://docs.databricks.com/aws/en/genie-one/skills#workspace-skills-and-skills-from-other-folders).)
- **Genie Agents and subagents:** Genie for Industries uses its Genie One skill to answer questions through a configured Genie Agent. That does not establish that the agent or its subagents directly load arbitrary shared skills. ([Genie for Industries](https://docs.databricks.com/aws/en/genie-one/genie-for-industries).)

The diagrams show selected sources of context, not a guarantee that every asset or record is automatically included in an answer. Query history can contribute learned knowledge about how data is used; the diagrams do not imply that table contents feed directly into the ontology.

AI-generated answers still require review against trusted sources.

## How the Layers Work Together

Consider a business user asking: “How did average revenue per transacting customer change by region from Q1 to Q2 2026?”

Suppose the finance team builds the following:

1. **Data:** A governed table, `finance.reporting.transactions`, contains `customer_id`, `region`, `transaction_date`, and `net_amount`. The team defines `net_amount` to include refunds.
2. **Semantics:** A metric view, `finance.reporting.customer_revenue_metrics`, defines average revenue per transacting customer as the sum of `net_amount` divided by the distinct count of `customer_id`. Both numerator and denominator exclude rows with no customer ID. Region and transaction date are available for grouping and filtering.
3. **Organization:** A Page in the Finance domain documents the definition, its owner, and the metric view as a related asset. It clarifies that “customer” means a customer with a transaction in the selected region and period, including a refund-only transaction—not every registered customer.
4. **Consumption:** A dashboard queries the metric view by region and quarter. A Genie Agent configured with the metric view can also answer questions about it. If questions later span finance and credit risk, the team could evaluate an attached credit-risk subagent.
5. **AI context:** Genie can use the Page and metric view as modeled knowledge, along with relevant learned knowledge, to help interpret the question. The user should inspect the selected sources and generated SQL.

For illustration, suppose the East region has $30,000 in net revenue from 200 transacting customers in Q1 2026 and $36,000 from 200 in Q2 2026. Average revenue per transacting customer rises from **$150 to $180**, or **20%**. The example below defines how to handle periods with no transacting customers.

The figures and asset names are illustrative. This is not a guaranteed execution path: the sources and queries used depend on the experience, configuration, and permissions.

### Example metric view

The following example assumes `finance.reporting.transactions` already exists with the columns above, including a date or timestamp for `transaction_date` and non-null `net_amount` values. Creating the view requires `SELECT` on the source, `USE CATALOG`, `USE SCHEMA`, and `CREATE TABLE` on the destination, and `CAN USE` on suitable compute. For this example, use a SQL warehouse or compute running Databricks Runtime 17.3 or above. ([Create a metric view](https://docs.databricks.com/aws/en/uc-semantics/metric-views/create); [metric view feature availability](https://docs.databricks.com/aws/en/uc-semantics/metric-views/feature-availability).)

```sql
CREATE VIEW finance.reporting.customer_revenue_metrics
WITH METRICS
LANGUAGE YAML
AS $$
version: 1.1
source: finance.reporting.transactions
filter: customer_id IS NOT NULL
dimensions:
  - name: region
    expr: region
  - name: transaction_date
    expr: transaction_date
measures:
  - name: revenue_per_transacting_customer
    expr: TRY_DIVIDE(SUM(net_amount), COUNT(DISTINCT customer_id))
$$;
```

Query the measure with `MEASURE()`, then compare Q2 with Q1 for each region:

```sql
WITH quarterly AS (
  SELECT
    region,
    DATE_TRUNC('QUARTER', transaction_date) AS quarter_start,
    MEASURE(revenue_per_transacting_customer) AS revenue_per_customer
  FROM finance.reporting.customer_revenue_metrics
  WHERE transaction_date >= DATE '2026-01-01'
    AND transaction_date < DATE '2026-07-01'
  GROUP BY ALL
)
SELECT
  q2.region,
  q1.revenue_per_customer AS q1_revenue_per_customer,
  q2.revenue_per_customer AS q2_revenue_per_customer,
  100.0 * TRY_DIVIDE(
    q2.revenue_per_customer - q1.revenue_per_customer,
    q1.revenue_per_customer
  ) AS percent_change
FROM quarterly AS q2
LEFT JOIN quarterly AS q1
  ON q2.region <=> q1.region
  AND q1.quarter_start = TIMESTAMP '2026-01-01 00:00:00'
WHERE q2.quarter_start = TIMESTAMP '2026-04-01 00:00:00'
ORDER BY q2.region;
```

The filter excludes rows without a customer ID from both the numerator and denominator. `SUM` ignores null amounts, but their customer IDs would still be counted, so validate the non-null assumption before using this definition. `TRY_DIVIDE` returns `NULL` for a zero denominator. The comparison returns `NULL` for the percentage change when Q1 is missing or its value is zero; regions without Q2 transactions have no result row. The sample dollar amounts above are illustrative, not data inserted by these statements.

## Why This Approach Matters

Thinking in layers helps teams address several common challenges:

- **Consistency:** Shared metric definitions reduce duplicated calculations and conflicting interpretations.
- **Discoverability:** Domains, Pages, and documentation give people more ways to find and understand assets.
- **Accessibility:** Dashboards and natural-language interfaces open up data exploration to more users.
- **Governance:** Unity Catalog provides a foundation for ownership, permissions, and other controls across supported assets.
- **Context:** Curated business definitions help people and AI tools interpret data more effectively.

These benefits depend on deliberate modeling, appropriate permissions, ownership, and ongoing maintenance.

## Getting Started

If you're building on Databricks, start with a small business question rather than trying to model the entire enterprise at once:

1. **Establish governance.** Organize the relevant catalogs and schemas, assign owners, and grant appropriate access.
2. **Define key metrics.** Agree on a small set of business definitions and implement them as metric views where appropriate.
3. **Organize the knowledge.** Use domains and Pages to make those definitions and related assets easier to find.
4. **Build a consumption experience.** Create a dashboard, notebook, or Genie Agent for the people who need the answers.
5. **Test and refine.** Check results against trusted sources, improve the underlying context, and review permissions over time.
6. **Extend selectively.** Add connectors, skills, or subagents when a clear use case calls for them.

The goal is not to add layers for their own sake. It's to connect reliable data, shared meaning, and practical tools so people can make better-informed decisions.

## Further Reading

- [Unity Catalog object model](https://docs.databricks.com/aws/en/database-objects/) and [securable objects](https://docs.databricks.com/aws/en/data-governance/unity-catalog/securable-objects)
- [Table types](https://docs.databricks.com/aws/en/tables/types), [views](https://docs.databricks.com/aws/en/views/), [metric views](https://docs.databricks.com/aws/en/uc-semantics/metric-views/), and [querying metric views](https://docs.databricks.com/aws/en/uc-semantics/metric-views/query)
- [Unity Catalog functions](https://docs.databricks.com/aws/en/udf/unity-catalog)
- [Unity Catalog wikis](https://docs.databricks.com/aws/en/uc-semantics/wikis), [domains and subdomains](https://docs.databricks.com/aws/en/uc-semantics/domains), and [Pages](https://docs.databricks.com/aws/en/uc-semantics/pages)
- [Genie Ontology](https://docs.databricks.com/aws/en/genie/genie-ontology/), [external knowledge sources](https://docs.databricks.com/aws/en/genie/genie-ontology/external-knowledge-sources/), [Genie Agents](https://docs.databricks.com/aws/en/genie-agents/), [Genie Search](https://docs.databricks.com/aws/en/genie/genie-ontology/search-index), and [Genie One MCP connections](https://docs.databricks.com/aws/en/genie-one/external-sources)
- [Connect a Genie Agent to MCP tools and sources](https://docs.databricks.com/aws/en/genie-agents/external-tools), [analyze files in volumes](https://docs.databricks.com/aws/en/genie-agents/volumes), and [add Genie Agents as subagents](https://docs.databricks.com/aws/en/genie-agents/set-up#subagents)
- [Skills support in Unity Gateway](https://docs.databricks.com/aws/en/agents/uc-skills/), [discover and use skills](https://docs.databricks.com/aws/en/agents/uc-skills/use-uc-skills), [create and share skills](https://docs.databricks.com/aws/en/agents/uc-skills/create-share-uc-skills), and [govern skills](https://docs.databricks.com/aws/en/ai-gateway/govern-skills)
- [Genie One skills](https://docs.databricks.com/aws/en/genie-one/skills), [Genie Code skills](https://docs.databricks.com/aws/en/genie-code/skills), and [Genie for Industries](https://docs.databricks.com/aws/en/genie-one/genie-for-industries)

**Disclaimer:** This article is for informational purposes. The layers are a conceptual model, not an official Databricks architecture. Examples are illustrative, and the sample SQL has not been tested in Databricks. Features and availability can change; Wikis, Genie subagents, and Unity Gateway Skills are Beta features. Consult the current Databricks documentation for requirements and release status.
