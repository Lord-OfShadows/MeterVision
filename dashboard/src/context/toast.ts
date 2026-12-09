import { createContext } from 'react'

export interface Toast {
  id: number
  message: string
  variant: 'success' | 'error' | 'info'
}

export interface ToastContextValue {
  showToast: (message: string, variant?: Toast['variant']) => void
}

export const ToastContext = createContext<ToastContextValue | undefined>(undefined)
