// The words for an upload's kind and state, shared by the uploader's screen and the
// administrator's (P-23). An unknown state code gets the generic text, never the code.
import type { UploadKind } from '../api/uploads'

export const KIND_LABELS: Readonly<Record<UploadKind, string>> = {
  new: 'عقد جديد',
  version: 'نسخة جديدة لعقد موجود',
  renewal: 'تجديد لعقد موجود',
}

export const STATE_LABELS: Readonly<Record<string, string>> = {
  queued: 'في الانتظار',
  processing: 'قيد المعالجة',
  awaiting_confirmation: 'بانتظار التأكيد',
  confirmed: 'مؤكد',
  rejected: 'مرفوض',
}

export const STATE_BADGES: Readonly<Record<string, string>> = {
  confirmed: 'badge badge--ok',
  rejected: 'badge badge--down',
}

export const STATE_UNKNOWN = 'حالة غير معروفة'
