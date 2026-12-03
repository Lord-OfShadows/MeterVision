import { apiClient, getPage } from './client'
import type { Image, ImageQuality } from '../types/api'
import { normalizeImage } from '../utils/apiNormalizers'

/** Admin / LCR. Newest first, paged. */
export async function listImages(params: { quality?: ImageQuality; page?: number; page_size?: number } = {}) {
  const page = await getPage<Image>('/images/', { ...params })
  return { ...page, rows: page.rows.map(normalizeImage) }
}
export async function getImage(id: string) { const r = await apiClient.get<Image>(`/images/${id}`); return normalizeImage(r.data) }
export async function deleteImage(id: string) { await apiClient.delete(`/images/${id}`) }
