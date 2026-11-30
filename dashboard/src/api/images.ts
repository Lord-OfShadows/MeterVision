import { apiClient, getPage } from './client'
import type { Image, ImageQuality } from '../types/api'

/** Admin / LCR. Newest first, paged. */
export function listImages(params: { quality?: ImageQuality; page?: number; page_size?: number } = {}) { return getPage<Image>('/images/', { ...params }) }
export async function getImage(id: string) { const r = await apiClient.get<Image>(`/images/${id}`); return r.data }
export async function deleteImage(id: string) { await apiClient.delete(`/images/${id}`) }
