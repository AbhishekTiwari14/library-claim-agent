# Decision Log — Library Contents Claim Agent

Use this file to record decisions actually made. Entries below are current planning recommendations and remain **provisional** until validated against the starter/reference, APIs and room setup.

## D-001 — Separate live capture from expensive processing
**Status:** Proposed  
**Decision:** Keep the voice/camera capture loop responsive; run deeper identification, pricing and report generation asynchronously.  
**Reason:** Slow model or web calls should not prevent the agent from guiding the sweep.  
**Trade-off:** More state management and processing status to maintain.  
**Revisit if:** The selected real-time platform offers a simpler reliable integrated pipeline.

## D-002 — Use deterministic packet construction and totals
**Status:** Proposed  
**Decision:** LLMs may interpret evidence, but application code validates the packet and computes all totals.  
**Reason:** Financial outputs must be auditable and arithmetic must be reproducible.  
**Trade-off:** More explicit schemas and validation code.  
**Revisit if:** Never relax the deterministic totals requirement.

## D-003 — Unknown is an acceptable result
**Status:** Required by assignment  
**Decision:** Leave unsupported title, edition, dimension or price fields empty/null and add a review reason.  
**Reason:** Unsupported certainty is worse than incomplete but honest evidence.  
**Trade-off:** Lower apparent completion rate, higher integrity.  
**Revisit if:** Never.

## D-004 — Metric scale must be explicit
**Status:** Proposed; highest technical risk  
**Decision:** Use a known reference or confirmed known dimension visible during the same sweep, with a documented scale method. If scale/geometry is not defensible, mark measurements unknown or low confidence.  
**Reason:** Monocular video alone does not yield centimetres. A known shelf dimension does not automatically reveal room depth.  
**Trade-off:** Requires calibration and may limit which room measurements can be reported.  
**Revisit if:** Ground-truth trials demonstrate a better method with comparable effort.

## D-005 — Retrieval-only pricing
**Status:** Required by assignment  
**Decision:** Never ask a model to recall or invent prices. Retrieve local replacement/used prices and preserve source, URL, date, currency and condition assumption.  
**Reason:** Claim values need traceable market evidence.  
**Trade-off:** Provider coverage and rate limits may leave some items unpriced.  
**Revisit if:** Provider choice changes; integrity rule does not.

## D-006 — Second-country comparison uses local sources
**Status:** Required by assignment  
**Decision:** Price the same 10 books using local listings in the second country. Label conversions only when local prices are unavailable.  
**Reason:** Currency conversion alone does not prove locale-aware pricing.  
**Trade-off:** Additional lookup work.  
**Revisit if:** Never silently replace this with conversion-only evidence.

## D-007 — Appraisal exclusions for exceptional items
**Status:** Required by assignment  
**Decision:** Rare, signed and antiquarian books are not automatically priced. Artwork defaults to appraisal unless confirmed as a print.  
**Reason:** These items need specialist assessment or confirmation.  
**Trade-off:** Some value is excluded from totals.  
**Revisit if:** User confirms an artwork is a print or reliable assignment-compliant evidence supports a permitted valuation.

## D-008 — Independent checker as stretch goal
**Status:** Preferred stretch; defer until core works  
**Decision:** Add a checker that flags duplicate items, evidence/text mismatches, unsupported prices, appraisal violations, scale issues, broken frame refs and arithmetic inconsistencies. It must not silently overwrite results.  
**Reason:** Reinforces evidence integrity and reviewability.  
**Trade-off:** Additional model/API calls and engineering time.  
**Revisit if:** Core requirements are not stable; drop it rather than compromising P0.

## D-009 — Proposed stack
**Status:** Provisional  
**Decision:** React + TypeScript frontend, FastAPI backend, SQLite and local frame storage, Pydantic contracts, OCR/vision provider adapters.  
**Reason:** Familiar frontend stack and a lightweight backend suitable for a time-boxed prototype.  
**Trade-off:** Python implementation may require extra ramp-up; selected live voice provider still needs feasibility testing.  
**Revisit if:** Starter/reference already provides a sound stack or a provider integration is materially easier elsewhere.

## D-010 — No claims without evaluation
**Status:** Required by assignment  
**Decision:** Report results against the full ground-truth set, including failures, and report latency per stage and cost per sweep.  
**Reason:** The assignment explicitly tests accuracy and honest failure analysis.  
**Trade-off:** Evaluation takes time that might otherwise go to features.  
**Revisit if:** Never omit failures; reduce feature scope instead.
