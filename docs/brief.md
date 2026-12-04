# Build LifeOS MVP: Research & Vendor Intelligence

## 1. Your role

Act as a senior product architect, full-stack engineer, AI systems engineer and UX designer.

Your task is to design and build the first functional MVP of **LifeOS**, a personal AI operating system.

The first capability to implement is:

**Sub-C: Research & Vendor Intelligence**

The initial real-world use case is researching all designer stores at Ambawatta One, Mehrauli, New Delhi, analysing their collections, customer reviews, reputation and price positioning, and producing a personalised shortlist of bridal designers.

This is NOT a standalone bridal-shopping application.

It is the first implementation of a reusable research capability that LifeOS can later use for researching wedding venues, doctors, hotels, employers, products, service providers and other categories.

Build the underlying infrastructure so that new research domains can be introduced through configuration rather than creating new agents or rewriting the research engine.

---

## 2. Core product philosophy

LifeOS should evolve into a personal operating system that understands the user, maintains long-term context, researches complex subjects, supports decisions and eventually executes approved actions.

Follow these principles:

1. Centralised personal intelligence: preferences, history, constraints and decisions should be stored centrally.
2. Reusable capabilities: do not create a separate AI agent for every activity.
3. Domain-independent architecture: research logic should work across multiple categories.
4. Context-aware intelligence: recommendations should reflect the user's actual preferences and circumstances.
5. Evidence-based reasoning: every important factual conclusion should be traceable to its source.
6. Human control: consequential actions require explicit user approval.
7. Progressive development: build a useful, functional MVP before expanding the platform.
8. No artificial complexity: do not introduce multiple agents, microservices or infrastructure components unless they solve a demonstrated problem.

---

## 3. Product architecture

Build the following logical architecture.

### A. Personal Intelligence Layer

This is the shared context layer of LifeOS.

It should maintain:

- User profile
- Preferences and interests
- Budget constraints
- Geographic preferences
- Historical decisions
- Explicit likes and dislikes
- Ongoing projects
- Important dates and deadlines
- User feedback
- Confidence and provenance of remembered preferences

The system must distinguish between:

- Explicitly stated preferences
- Inferred preferences
- Temporary requirements
- Historical decisions
- Current constraints

Never treat an inference as a confirmed user preference.

The user must be able to inspect, correct and update their preference profile.

### B. Reusable Capability Layer

Implement the following capability structure, but prioritise Research & Vendor Intelligence for this MVP.

**Sub-C: Research & Vendor Intelligence**

Responsible for:

- Requirement extraction
- Market and vendor discovery
- Research orchestration
- Information extraction
- Review analysis
- Portfolio and offering analysis
- Price positioning
- Evidence collection
- Personalised matching
- Ranking and comparison
- Shortlist generation
- Feedback capture

Other future capabilities may include:

- Knowledge and Memory
- Planning and Coordination
- Execution and Automation
- Analysis and Decision Intelligence

Do not implement these future capabilities prematurely. However, ensure the architecture does not prevent their integration.

### C. Domain Configuration Layer

The research engine must not contain hardcoded bridal-specific logic.

Instead, create configurable research profiles.

A research profile should define:

- Domain
- Research objective
- Entity type
- Geographic scope
- Discovery criteria
- Research dimensions
- Required information fields
- User preferences
- Evaluation criteria
- Scoring weights
- Output format
- Research completeness requirements

The first profile will be `bridal_designer_research`.

Design the configuration so a future `wedding_venue_research` or `healthcare_provider_research` profile can reuse the same engine.

### D. Interface Layer

Create a central LifeOS interface with:

- A conversational research input
- Research project workspace
- Research progress and source coverage
- Structured comparison views
- Personalised recommendations
- Shortlists
- Saved decisions
- Preference profile
- Research history

The interface should be responsive across desktop, tablet and mobile.

---

## 4. Research & Vendor Intelligence: Core workflow

Implement the following reusable workflow.

### Step 1: Understand the requirement

Allow the user to describe a research requirement in natural language.

Use an LLM to extract:

- Objective
- Entity category
- Location
- Budget
- Preferences
- Constraints
- Required research depth
- Desired output

Ask clarifying questions only when essential information is missing.

Display the extracted requirements so the user can correct them.

### Step 2: Discover the market

Identify relevant entities using available search and browsing capabilities.

For the first use case:

- Discover all designer stores operating at Ambawatta One.
- Identify designer names and associated brands.
- Verify their current presence at the location.
- Identify official websites and relevant public social profiles.
- Identify available bridal collections and archives.
- Record the source and date of discovery.

Do not invent store listings or claim complete coverage without verification.

Maintain a discovery ledger showing:

- Identified entities
- Verified entities
- Unverified entities
- Duplicate entities
- Sources checked
- Coverage gaps

### Step 3: Conduct detailed research

For every discovered designer, collect information across configurable dimensions.

For the bridal profile, investigate:

**Brand identity**
- Designer background
- Design philosophy
- Signature aesthetic
- Known collections
- Specialisation

**Collection intelligence**
- Bridal collections
- Historical collections
- Lookbooks
- Runway appearances
- Representative designs
- Silhouettes
- Embroidery
- Fabrics
- Colour palettes
- Craftsmanship
- Customisation possibilities

**Commercial intelligence**
- Approximate bridal price positioning
- Entry-level pricing, where available
- Customisation costs, where available
- Whether the designer appears compatible with the user's budget
- Confidence level for all price estimates

**Customer experience**
- Customer reviews
- Recurring positive feedback
- Recurring complaints
- Delivery reliability
- Communication
- Alterations
- Quality concerns
- Value for money

Use public and authorised sources. Do not bypass access controls or claim access to private accounts.

### Step 4: Structure the information

Convert research into structured records.

Every important finding should contain:

- Entity ID
- Research project ID
- Research category
- Extracted information
- Source URL
- Source type
- Date accessed
- Publication date, if known
- Confidence level
- Verification status

Distinguish clearly between:

- Verified facts
- Official brand claims
- Customer-reported experiences
- Third-party reporting
- AI-generated inferences
- Unavailable information

Do not present promotional claims as independent evidence.

### Step 5: Understand the user

Build a reusable preference intelligence system.

For the initial bridal use case, seed the profile with the following known preferences:

- Budget: ₹1–1.5 lakh for the bridal lehenga.
- Aesthetic: vintage and old-world royal.
- Preference for distinctive craftsmanship and characterful design.
- Interest in historical design influences.
- Preference for elegant, timeless aesthetics rather than generic contemporary bridal styling.

Treat these as initial inputs, not a complete design identity.

Develop a visual preference calibration workflow:

- Present representative designs from different designers and collections.
- Allow the user to select like, dislike, neutral or unsure.
- Allow the user to compare two designs.
- Capture reasons for preferences where possible.
- Extract visual characteristics from selected designs.
- Update the preference profile based on repeated signals.

Learn attributes such as:

- Silhouette
- Embroidery density
- Embroidery style
- Fabric
- Colour
- Motifs
- Historical influences
- Ornamentation
- Styling
- Overall aesthetic

Avoid forcing the user to upload hundreds of Pinterest screenshots.

Existing user context should be reused where available and authorised. External inspiration-board integrations can be added later.

### Step 6: Match and rank

Build a configurable scoring engine.

Initial illustrative bridal scoring:

| Dimension | Weight |
|---|---:|
| Aesthetic alignment | 30% |
| Craftsmanship | 20% |
| Budget compatibility | 20% |
| Collection diversity | 10% |
| Customer experience | 10% |
| Reputation | 10% |

Weights must be configurable by research profile.

For every score:

- Explain why the entity received that score.
- Show the supporting evidence.
- Identify missing information.
- Distinguish evidence-backed scoring from subjective inference.
- Avoid false precision.

The ranking should not automatically favour brands with more online content or reviews.

### Step 7: Generate decision-ready outputs

Generate:

1. Complete discovered vendor directory.
2. Research coverage report.
3. Vendor profiles.
4. Representative collection images, where usage is permitted.
5. Customer review summaries.
6. Price positioning.
7. Personalised match scores.
8. Comparison matrix.
9. Recommended shortlist.
10. Reasons for inclusion and exclusion.
11. Questions to ask vendors.
12. Recommended visit sequence.
13. Source bibliography.

The user should be able to save, reject or modify shortlisted entities.

### Step 8: Learn from decisions

Capture user feedback:

- Shortlisted
- Rejected
- Visited
- Contacted
- Purchased
- Changed preference
- Budget revised

Use this information to improve future recommendations.

Do not silently overwrite explicit preferences based on a single interaction.

---

## 5. First MVP: Ambawatta One bridal research

Create the initial research project with the following configuration:

**Project name:** Bridal Designer Discovery

**Location:** Ambawatta One, Mehrauli, New Delhi.

**Objective:** Identify and shortlist the most suitable bridal designers without requiring the user to physically visit every store.

**Budget:** ₹1–1.5 lakh.

**Initial aesthetic:** Vintage / old-world royal.

**Research requirements:**

- Discover all designer stores at Ambawatta One.
- Verify the current store directory.
- Research every relevant designer.
- Analyse available collections and archives.
- Examine customer reviews and recurring service issues.
- Estimate bridal price positioning.
- Identify budget-compatible designers.
- Build a personalised comparison.
- Recommend approximately 5–7 stores for further consideration.

The system must not limit discovery to brands already familiar to the user.

Completeness of market discovery is a key success criterion.

---

## 6. Suggested technical architecture

Use a modular, maintainable architecture.

Suggested stack:

**Frontend**
- Next.js
- TypeScript
- Responsive UI
- Clean dashboard and conversational interface

**Backend**
- Python with FastAPI, or an equivalent well-structured backend
- Modular service architecture
- API-first design

**Database**
- Supabase / PostgreSQL
- Structured tables for users, preferences, research projects, entities, sources, findings, scores, feedback and decisions
- Vector search where semantic retrieval is useful

**AI**
- OpenAI models for reasoning, extraction, synthesis and multimodal analysis
- Tool-assisted web research
- Structured output schemas
- Explicit source attribution

**Automation**
- Keep workflow orchestration modular.
- n8n can be integrated where useful for external integrations and background workflows.
- Do not make n8n a hard dependency for every internal operation.

**Storage**
- Store research metadata and source references.
- Store permitted image assets or references.
- Respect source licensing and usage restrictions.

Do not overengineer the MVP with microservices.

---

## 7. Suggested data model

Design a relational data model around these core entities:

- Users
- UserPreferences
- PreferenceSignals
- ResearchProjects
- ResearchProfiles
- ResearchRuns
- Entities
- EntityLocations
- Sources
- ResearchFindings
- Reviews
- CollectionItems
- EvaluationCriteria
- EntityScores
- Shortlists
- UserDecisions
- FeedbackEvents
- Tasks

Use appropriate relationships, timestamps and audit fields.

The system should support multiple users eventually, even if the first deployment is single-user.

---

## 8. Non-functional requirements

Prioritise:

- Reliable source attribution
- Data quality
- Research traceability
- Secure handling of personal data
- Configurable research logic
- Maintainable code
- Responsive design
- Error handling
- Retry mechanisms
- Background research execution
- Research history
- Cost visibility for AI and browsing operations

Do not fabricate data when information cannot be found.

If the research engine cannot verify something, explicitly report that limitation.

Keep private and sensitive information permission-restricted. The bridal research workflow must not access unrelated personal health data.

---

## 9. Development approach

Do not immediately generate a large codebase.

Follow this order:

**Phase 1: Architecture**
- Inspect the available development environment.
- Identify existing code and infrastructure.
- Define system architecture.
- Define database schema.
- Define API contracts.
- Identify external dependencies and their limitations.

**Phase 2: Foundation**
- Build the LifeOS shell.
- Implement user context and preference storage.
- Implement research project management.
- Implement domain configuration.

**Phase 3: Research engine**
- Implement discovery.
- Implement source collection.
- Implement structured extraction.
- Implement research synthesis.
- Implement scoring and ranking.

**Phase 4: Bridal research profile**
- Configure the Ambawatta One research project.
- Implement collection and review analysis.
- Implement preference calibration.
- Implement personalised shortlisting.

**Phase 5: Interface**
- Build vendor profiles.
- Build comparison views.
- Build research progress and coverage views.
- Build shortlist management.
- Build preference editing.

**Phase 6: Validation**
- Test the complete research workflow.
- Validate source attribution.
- Test duplicate detection.
- Test incomplete research.
- Test preference updates.
- Test mobile responsiveness.
- Document limitations.

At every stage, produce working software rather than only architecture documents or mockups.

---

## 10. Definition of done

The MVP is successful when:

1. A user can create a research request using natural language.
2. The system extracts and confirms the requirements.
3. The system discovers and records relevant vendors.
4. It can research each vendor using multiple public sources.
5. It stores structured findings with traceable evidence.
6. It analyses reviews and offerings.
7. It uses the user's preference profile to evaluate candidates.
8. It produces explainable rankings and a shortlist.
9. The user can correct preferences and provide feedback.
10. The system remembers decisions for future research.
11. A second domain can be introduced through configuration without rewriting the core research workflow.

**Most important acceptance test:**

After successfully researching bridal designers at Ambawatta One, create a second research project for wedding venues around Noida using the same research engine.

The second project should require a new domain configuration, not a new agent or a completely separate application.

That is the proof that we have built a reusable LifeOS capability.

---

## Final instruction

Think like an architect building a long-term personal operating system, not a developer building a one-off AI shopping tool.

Keep the architecture extensible, the implementation practical and the user experience simple.

Prioritise a working, evidence-backed Research & Vendor Intelligence MVP over speculative future features.

Before making major architectural assumptions, explain the trade-offs and recommend the simplest approach that preserves the long-term LifeOS vision.