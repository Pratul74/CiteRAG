export function ThemeToggle({ value, onChange }) {
  return <label className="theme-toggle">Theme
    <select aria-label="Theme" value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option>
    </select>
  </label>;
}
