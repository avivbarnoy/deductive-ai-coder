import type { CalibrationMergePolicy } from "../types/api";

export interface BatchCaseCodedResult {
  case_id: string;
  assigned_codes: string[];
  assigned_labels: string[];
  protocol_version_id: string;
  model_name: string;
  ai_error: string | null;
  skipped_blank: boolean;
  coding_source: "ai" | "human_calibration_retained" | "blank_skipped" | "error";
}

export interface BatchCheckpointRecord {
  key: string;
  project_id: string;
  protocol_version_id: string;
  started_at_utc: string;
  updated_at_utc: string;
  text_column: string;
  context_columns: string[];
  calibration_merge_policy: CalibrationMergePolicy;
  results_by_case_id: Record<string, BatchCaseCodedResult>;
}

const DB_NAME = "deductive_ai_coder_stage3_checkpoints";
const STORE_NAME = "checkpoints";
const DB_VERSION = 1;

// Graceful in-memory fallback when IndexedDB is unavailable (e.g., Node/Vitest or restricted browsers)
const memoryFallback = new Map<string, BatchCheckpointRecord>();

export function buildCheckpointKey(projectId: string, protocolVersionId: string): string {
  return `${projectId}::${protocolVersionId}`;
}

function hasIndexedDb(): boolean {
  return typeof indexedDB !== "undefined" && indexedDB !== null;
}

function openCheckpointDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "key" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Could not open IndexedDB."));
  });
}

export async function loadBatchCheckpoint(
  projectId: string,
  protocolVersionId: string
): Promise<BatchCheckpointRecord | null> {
  const key = buildCheckpointKey(projectId, protocolVersionId);
  if (!hasIndexedDb()) {
    return memoryFallback.get(key) ?? null;
  }
  try {
    const db = await openCheckpointDb();
    return await new Promise<BatchCheckpointRecord | null>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const req = tx.objectStore(STORE_NAME).get(key);
      req.onsuccess = () => resolve((req.result as BatchCheckpointRecord | undefined) ?? null);
      req.onerror = () => reject(req.error);
      tx.oncomplete = () => db.close();
    });
  } catch {
    return memoryFallback.get(key) ?? null;
  }
}

export async function saveBatchCheckpoint(record: BatchCheckpointRecord): Promise<void> {
  const updated: BatchCheckpointRecord = {
    ...record,
    key: buildCheckpointKey(record.project_id, record.protocol_version_id),
    updated_at_utc: new Date().toISOString(),
  };
  memoryFallback.set(updated.key, updated);
  if (!hasIndexedDb()) {
    return;
  }
  try {
    const db = await openCheckpointDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      tx.objectStore(STORE_NAME).put(updated);
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
      tx.onerror = () => {
        db.close();
        reject(tx.error);
      };
    });
  } catch {
    // Memory fallback already updated above
  }
}

export async function purgeBatchCheckpoint(
  projectId: string,
  protocolVersionId: string
): Promise<void> {
  const key = buildCheckpointKey(projectId, protocolVersionId);
  memoryFallback.delete(key);
  if (!hasIndexedDb()) {
    return;
  }
  try {
    const db = await openCheckpointDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      tx.objectStore(STORE_NAME).delete(key);
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
      tx.onerror = () => {
        db.close();
        reject(tx.error);
      };
    });
  } catch {
    // Ignored cleanly
  }
}

export async function purgeAllBatchCheckpoints(): Promise<void> {
  memoryFallback.clear();
  if (!hasIndexedDb()) {
    return;
  }
  try {
    const db = await openCheckpointDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      tx.objectStore(STORE_NAME).clear();
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
      tx.onerror = () => {
        db.close();
        reject(tx.error);
      };
    });
  } catch {
    // Ignored cleanly
  }
}
