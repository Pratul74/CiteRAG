module.exports = {
  root: true,
  ignorePatterns: ['app.js', 'styles.css', 'index.html', 'legacy/**', 'dist/**', 'node_modules/**', 'coverage/**', 'test-results/**', 'playwright-report/**'],
  env: { browser: true, es2022: true, node: true },
  parserOptions: { ecmaVersion: 'latest', sourceType: 'module', ecmaFeatures: { jsx: true } },
  plugins: ['react', 'react-hooks', 'jsx-a11y'],
  extends: ['eslint:recommended', 'plugin:react/recommended', 'plugin:react-hooks/recommended', 'plugin:jsx-a11y/recommended'],
  settings: { react: { version: 'detect' } },
  rules: { 'react/react-in-jsx-scope': 'off', 'react/prop-types': 'off', 'react/no-danger': 'error', 'no-unused-vars': ['error', { argsIgnorePattern: '^_' }] },
};
