import { type ReactNode, useState } from 'react';
import { MoonIcon, ScreenIcon, SunIcon } from './icons';
import { chooseTheme, savedTheme, type ThemeChoice } from './theme';

const CHOICES: { value: ThemeChoice; label: string; icon: () => ReactNode }[] = [
  { value: 'light', label: 'Light', icon: SunIcon },
  { value: 'system', label: 'Same as the system', icon: ScreenIcon },
  { value: 'dark', label: 'Dark', icon: MoonIcon },
];

export function ThemeSwitch() {
  const [choice, setChoice] = useState(savedTheme);
  return (
    <fieldset className="segmented theme-switch">
      <legend className="visually-hidden">Theme</legend>
      {CHOICES.map((c) => (
        <label key={c.value} title={c.label}>
          <input
            type="radio"
            name="theme"
            className="visually-hidden"
            checked={choice === c.value}
            aria-label={c.label}
            onChange={() => {
              setChoice(c.value);
              chooseTheme(c.value);
            }}
          />
          <c.icon />
        </label>
      ))}
    </fieldset>
  );
}
