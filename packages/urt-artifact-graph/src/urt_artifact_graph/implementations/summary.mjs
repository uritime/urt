// Catalog-only example. No file, network, process or CI API.
export function summary(data) {
  return {scenario_urn: data.scenario_urn, production_gate: "HOLD"};
}
