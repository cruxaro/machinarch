import tseslint from 'typescript-eslint';

export default tseslint.config(
  { ignores: ['dist/**', 'test-results/**', 'playwright-report/**', 'src/api.generated.ts'] },
  ...tseslint.configs.recommended,
  {
    files: ['src/**/*.{ts,tsx}', 'e2e/**/*.ts'],
    rules: { 'no-constant-binary-expression': 'error', 'no-unreachable': 'error', 'eqeqeq': ['error', 'always', { null: 'ignore' }] },
  },
);
