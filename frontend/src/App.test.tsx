import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import App from './App'

test('renders the AURA skeleton heading', () => {
  const markup = renderToStaticMarkup(<App />)

  expect(markup).toMatch(/^<main[^>]*><h1[^>]*>AURA \(skeleton\)<\/h1><\/main>$/)
})
