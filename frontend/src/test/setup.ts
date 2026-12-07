import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// 未开启 globals 时 Testing Library 不会自动清理，用例之间会残留 DOM
afterEach(cleanup)
