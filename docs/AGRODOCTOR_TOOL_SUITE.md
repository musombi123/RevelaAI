# AgroDoctor deterministic tool suite

AgroDoctor is a specialist agricultural tool package inside RevelaAI. It is not a separate model, provider, service, or database. It registers through the existing Gemini function-tool gateway and executes local Python calculations in `ai/agrodoctor_tools.py`.

The model is used only by the existing RevelaAI conversation pipeline to select and explain a relevant tool. The calculator implementation itself is deterministic: it does not call a model, a remote API, or a database.

## Availability and access control

AgroDoctor functions are declared only when all of the following are true:

- The authenticated request resolves to the Shamba hub.
- The request has a verified user identity.
- RevelaCode's existing entitlement service confirms `hub=shamba` and `feature=advanced_analytics`.

The tool dispatcher repeats the Shamba entitlement check immediately before execution. Missing authentication, a denied entitlement, or an entitlement-service failure fails closed. Other RevelaAI hubs do not receive AgroDoctor function declarations.

The same conversation capability flag is passed through the existing Chat, AI workspace, voice-transcript and Live Vision chat-handoff paths. The existing specialized Shamba leaf and soil image diagnostics remain in `POST /api/vision/analyze`; AgroDoctor does not duplicate or replace that camera workflow.

## Initial calculator catalogue

| Tool | Required user-supplied inputs | Output |
| --- | --- | --- |
| `revelaai_agro_fertilizer_calculator` | Field area, target nutrient rate, guaranteed nutrient percentage | Total nutrient mass, fertilizer-product mass, optional bag equivalent |
| `revelaai_agro_irrigation_calculator` | Area, reference ET, crop coefficient, effective rainfall, application efficiency | Crop ET, net/gross irrigation depth, litres and cubic metres per day |
| `revelaai_agro_plant_population_calculator` | Area, row spacing, in-row plant spacing | Theoretical plant population |
| `revelaai_agro_seed_rate_calculator` | Area, target stand, thousand-seed weight, tested germination and purity | Estimated seeds and seed mass |
| `revelaai_agro_profitability_calculator` | Area, expected yield, sale price, total production costs, currency | Production, gross revenue, profit/loss, margin and break-even price |

Area units accepted by all relevant tools are square metres, hectares and acres.

## Agronomic guardrails

- A fertilizer calculation converts a supplied target nutrient rate and product analysis into product mass. It does not decide the correct nutrient rate.
- Irrigation requires explicit reference evapotranspiration, crop coefficient, effective rainfall and application efficiency. The tool does not silently invent local weather or a crop-stage coefficient.
- Plant population is a theoretical uniform-grid estimate. It excludes headlands, paths, field shape, emergence failure, thinning and mortality.
- Seed rate relies on seed-lot test data supplied by the caller. It does not recommend an agronomically appropriate target stand.
- Profitability is a scenario estimate. It does not forecast yields, market prices or guarantee profit.
- None of these calculators diagnoses crop disease, infers soil chemistry from a photograph, or prescribes pesticides or chemical application rates.

The existing leaf and soil Live Vision prompts continue to distinguish visible observations from inferred causes. Bare-soil colour is not treated as a measurement of pH, N-P-K, micronutrients, salinity or CEC.

## Extension convention

New AgroDoctor tools should:

1. Be implemented as bounded deterministic handlers with explicit input validation.
2. Expose a typed function declaration in `AGRODOCTOR_TOOL_DECLARATIONS`.
3. Be registered in `_HANDLERS` and tested in `tests/test_agrodoctor_tools.py`.
4. Be dispatched only through `ai/gemini_tool_gateway.py`, with the same Shamba entitlement and audit/meter path.
5. Return structured inputs, results and assumptions so the existing frontend can render a trustworthy report.

Do not create a per-tool URL, provider configuration, model, persistence layer or parallel entitlement system.
