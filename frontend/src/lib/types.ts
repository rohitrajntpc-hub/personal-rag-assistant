export interface Profile {
  display_name: string;
  locale: string;
  bio: string;
  preferences: Record<string, unknown>;
}

export interface User {
  id: string;
  email: string;
  is_active: boolean;
  is_verified: boolean;
  created_at: string;
  profile?: Profile | null;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user: User;
}

export interface DocumentItem {
  id: string;
  filename: string;
  content_type: string;
  extension: string;
  size_bytes: number;
  sha256: string;
  status: 'queued' | 'processing' | 'ready' | 'failed' | string;
  page_count: number;
  chunk_size: number;
  chunk_overlap: number;
  collection_id: string | null;
  error_message: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface DocumentListResponse {
  items: DocumentItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface ChunkPreview {
  id: string;
  chunk_index: number;
  page_number: number;
  text: string;
  metadata: Record<string, unknown>;
}

export interface DocumentPreview {
  document: DocumentItem;
  chunks: ChunkPreview[];
  total_chunks: number;
}

export interface CollectionItem {
  id: string;
  name: string;
  description: string;
  created_at: string;
  document_count: number;
}

export interface Citation {
  index: number;
  document_id: string;
  filename: string;
  page_number: number;
  chunk_id: string;
  snippet: string;
  score?: number;
  url?: string | null;
}

export interface MessageItem {
  id: string;
  role: string;
  content: string;
  citations: Citation[];
  model?: string;
  used_fallback?: boolean;
  created_at: string;
}

export interface ConversationItem {
  id: string;
  title: string;
  model?: string;
  selected_document_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends ConversationItem {
  summary?: string;
  messages: MessageItem[];
}

export interface MemoryItem {
  id: string;
  category: string;
  content: string;
  confidence: number;
  importance: number;
  status: 'pending' | 'approved' | 'archived' | string;
  source_type: string;
  superseded_by: string | null;
  keywords: string[];
  access_count: number;
  last_used_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MemoryHistoryItem {
  id: string;
  memory_id: string;
  action: string;
  old_content: string | null;
  new_content: string | null;
  old_category: string | null;
  new_category: string | null;
  note: string;
  created_at: string;
}

export interface VerificationReport {
  claims: Array<{ text: string; supported: boolean; overlap_score: number; evidence: any }>;
  coverage_score: number;
  retrieval_confidence: number;
  unsupported: any[];
  conflicts: any[];
  evidence: any[];
  information_unavailable: boolean;
  summary?: string;
}

export interface GraphEntity {
  id: string;
  name: string;
  canonical_name: string;
  entity_type: string;
  description: string;
  aliases: string[];
  degree: number;
  created_at: string;
}

export interface GraphRelationship {
  id: string;
  source_entity_id: string;
  target_entity_id: string;
  source_name: string;
  target_name: string;
  relation: string;
  confidence: number;
  status: string;
  sources: Array<{ id: string; source_type: string; document_id: string | null; chunk_id: string | null; memory_id: string | null; page_number: number | null; snippet: string }>;
}

export interface ResearchReport {
  id: string;
  question: string;
  markdown: string;
  sections: any[];
  gaps: string[];
  sources: any[];
  citations: Citation[];
  verification?: VerificationReport;
  created_at: string;
}

export interface StudyDeck {
  id: string;
  title: string;
  kind: string;
  language: string;
  difficulty: string;
  item_count?: number;
  items?: any[];
  source_citations?: Citation[];
  created_at: string;
}

export interface ActionItem {
  id: string;
  text: string;
  status: string;
  due_hint: string;
  source_type: string;
  confidence: number;
  created_at: string;
  completed_at: string | null;
}

export interface Briefing {
  id: string;
  period: string;
  markdown: string;
  sections: any;
  stats: Record<string, number>;
  created_at: string;
}

export interface SearchResult {
  chunk_id: string;
  document_id: string;
  filename: string;
  page_number: number;
  snippet: string;
  text: string;
  score: number;
  vector_score: number;
  keyword_score: number;
  created_at: string | null;
}

export interface SearchResponse {
  query: string;
  mode: string;
  total: number;
  results: SearchResult[];
  took_ms: number;
}

export interface AgentInfo {
  name: string;
  label: string;
  description: string;
  requires_approval: boolean;
}

export interface ToolLog {
  tool: string;
  args: Record<string, unknown>;
  status: string;
  result_summary: string;
  duration_ms?: number;
  timestamp: string;
}

export interface AgentExecution {
  id: string;
  agent_name: string;
  status: string;
  input_data: Record<string, any>;
  output_data: Record<string, any>;
  tool_logs: ToolLog[];
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
  created_at: string;
}

export interface StatsOverview {
  documents_total: number;
  documents_ready: number;
  documents_processing: number;
  chunks: number;
  collections: number;
  conversations: number;
  memories: number;
  messages: number;
  storage_bytes: number;
  chat_calls: number;
  search_calls: number;
  fallback_calls: number;
  llm_configured: boolean;
  configured_providers: string[];
}
