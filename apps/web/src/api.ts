import type { AgentResponse, EvalSummary, Profile } from "./types";

const API_BASE = "http://localhost:8000";

export interface TurnRequest {
  session_id: string;
  message: string;
  profile: Profile;
  user_lat: number;
  user_lng: number;
  delivery_address: string;
  confirmed: boolean;
}

export async function sendTurn(request: TurnRequest): Promise<AgentResponse> {
  const response = await fetch(`${API_BASE}/agent/turn`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!response.ok) {
    throw new Error(`Agent turn failed (${response.status})`);
  }
  return response.json() as Promise<AgentResponse>;
}

export async function getEvalSummary(): Promise<EvalSummary> {
  const response = await fetch(`${API_BASE}/eval/summary`);
  if (!response.ok) {
    throw new Error(`M6 summary unavailable (${response.status})`);
  }
  return response.json() as Promise<EvalSummary>;
}
