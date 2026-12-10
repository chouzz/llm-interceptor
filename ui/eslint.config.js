import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
    },
    rules: {
      'no-restricted-syntax': [
        'error',
        {
          selector:
            'JSXAttribute[name.name="className"] Literal[value=/\\b(?:min-|max-)?w-\\[(?!1px\\])\\d+(?:px|rem|em)\\]/]',
          message:
            'Avoid hardcoded pixel/rem/em widths in className; use flex/min-w-0/truncate or percentage widths so resizable panes adapt cleanly.',
        },
        {
          selector:
            'JSXAttribute[name.name="className"] TemplateElement[value.raw=/\\b(?:min-|max-)?w-\\[(?!1px\\])\\d+(?:px|rem|em)\\]/]',
          message:
            'Avoid hardcoded pixel/rem/em widths in className; use flex/min-w-0/truncate or percentage widths so resizable panes adapt cleanly.',
        },
      ],
    },
  },
])
