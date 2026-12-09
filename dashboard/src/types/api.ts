export interface APIResponse<T> {
  success: boolean
  message: string
  data: T
  timestamp: string
}
export interface SuccessResponse {
  success: boolean
  message: string
  timestamp: string
}
export type UserRole = 'admin' | 'officer' | 'lcr'
export type ReadingStatus = 'pending' | 'completed' | 'review' | 'rejected'
export type ImageQuality = 'ok' | 'blur' | 'reflection' | 'irrelevant'
export type LCRStatus = 'pending' | 'approved' | 'rejected' | 'revisit_required'
export type AnomalyStatus = 'pending' | 'resolved'
export type SyncStatus = 'pending' | 'success' | 'failed'
export type MeterType = 'digital' | 'electromechanical'
export type NotificationType = 'assignment' | 'anomaly' | 'lcr' | 'sync' | 'system'
export type AIClassification = string
/** OCR vs officer-entered reading (ocr_results.validation_status). */
export type ValidationStatus = 'pending' | 'match' | 'mismatch' | 'inconclusive' | 'unsupported'

export interface DashboardFilter {
  from_date?: string
  to_date?: string
  subdivision?: string
  officer_id?: string
}
export interface DashboardResponse {
  summary: {
    total_consumers: number
    total_readings: number
    completed_today: number
    pending_readings: number
    review_readings?: number
    anomalies: number
    pending_lcr: number
    offline_pending: number
    sync_failed?: number
  }
  trends: { date: string; readings: number; anomalies: number }[]
}

export interface Reading {
  id: string
  consumer_id: string
  officer_id: string
  reading_value: number
  previous_reading: number | null
  units_consumed: number | null
  status: ReadingStatus
  created_at: string
  captured_at?: string | null
  updated_at?: string | null
  latitude?: number | null
  longitude?: number | null
  client_reading_id?: string | null
  /** officer's value, kept when a reviewer approved with a corrected reading */
  original_reading_value?: number | null
  reviewed_by?: string | null
  reviewed_at?: string | null
  review_remarks?: string | null
}
export interface Image {
  id: string
  reading_id: string
  image_url: string
  quality: ImageQuality
  classification: AIClassification | null
  blur_score: number | null
  uploaded_at: string
  crop_blur_score?: number | null
  glare_ratio?: number | null
  width?: number | null
  height?: number | null
}
export interface OCRResult {
  id: string
  reading_id: string
  image_id?: string | null
  status: 'success' | 'failed' | 'low_confidence' | 'verified'
  predicted_reading: string | null
  confidence: number | null
  reading_source?: string | null
  model_version?: string | null
  classification?: AIClassification | null
  quality_category?: string | null
  meter_type?: string | null
  processing_time_ms?: number | null
  processed_at: string
  validation_status?: ValidationStatus | null
  officer_reading?: number | null
  reading_difference?: number | null
  meter_number_check?: string | null
  verified_reading?: string | null
  verified_by?: string | null
  verified_at?: string | null
  verification_remarks?: string | null
  raw_output?: Record<string, unknown> | null
}
export interface Anomaly {
  id: string
  reading_id: string
  anomaly_type?: string | null
  reason: string | null
  severity: string | null
  status: AnomalyStatus
  detected_by?: string | null
  details?: Record<string, unknown> | null
  created_at: string
  resolved_at?: string | null
}
export interface ConsumerSummary {
  id: string
  consumer_number?: string
  consumer_name?: string
  meter_number?: string
  meter_type?: MeterType
  subdivision?: string | null
  [key: string]: unknown
}

export interface AIFeedback {
  outcome: 'accepted' | 'edited' | 'rejected' | 'not_offered' | 'unavailable'
  decision?: 'auto_suggest' | 'needs_confirmation' | 'manual' | null
  suggested_reading?: string | null
  display_type?: string | null
  reasons?: string[]
  detector_confidence?: number | null
  reader_confidence?: number | null
  variant_agreement?: number | null
  model_version?: string | null
  created_at?: string | null
  matches_officer_reading?: boolean | null
}

export interface ReadingDetails {
  reading: Reading
  consumer?: ConsumerSummary | null
  image: Image | null
  ocr: OCRResult | null
  anomaly: Anomaly | null
  anomalies?: Anomaly[]
  lcr_case?: LCRCase | null
  ai_feedback?: AIFeedback | null
}
export interface Consumer {
  id: string
  consumer_number: string
  account_number: string
  consumer_name: string
  address: string
  phone_number?: string | null
  meter_number: string
  meter_type: MeterType
  subdivision: string | null
  feeder: string | null
  cycle: string | null
  previous_reading?: number | null
  is_active?: boolean
  archived_at?: string | null
}
export interface User {
  id: string
  name: string
  email: string
  role: UserRole
  phone_number?: string | null
  is_active?: boolean
}
export interface LCRCase {
  id: string
  reading_id: string
  anomaly_id?: string | null
  assigned_to: string | null
  status: LCRStatus
  remarks: string | null
  corrected_reading?: number | null
  reviewed_by?: string | null
  reviewed_at?: string | null
  created_at?: string | null
  updated_at: string
}
export interface Notification {
  id: string
  title: string
  message: string
  notification_type: NotificationType
  is_read: boolean
  created_at: string
  entity_type?: string | null
  entity_id?: string | null
}
export interface SyncQueueItem {
  id: string
  device_id: string | null
  reading_id: string
  client_reading_id?: string | null
  status: SyncStatus
  retry_count: number
  last_error?: string | null
  created_at: string
  reading_status?: string | null
}
export interface Assignment {
  id: string
  officer_id: string
  consumer_id: string
  assigned_by?: string | null
  assigned_at?: string | null
  is_active: boolean
}
export interface AuditLog {
  id: string
  user_id: string | null
  action: string
  entity_type: string | null
  entity_id: string | null
  description: string | null
  metadata?: Record<string, unknown> | null
  ip_address?: string | null
  created_at: string
}

export interface LoginRequest {
  email: string
  password: string
}
export interface LoginData {
  access_token: string
  refresh_token: string
  token_type: string
  user_id: string
  name: string
  email: string
  role: UserRole
}
export interface UserProfile {
  id: string
  name: string
  email: string
  role: UserRole
  phone_number?: string | null
  last_login?: string | null
  created_at: string
}
export interface UpdateProfileRequest {
  name?: string
  phone_number?: string
}
