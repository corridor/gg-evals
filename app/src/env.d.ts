/// <reference types="@electron-forge/plugin-vite/forge-vite-env" />
/// <reference types="vite/client" />

declare module 'electron-squirrel-startup' {
  /** True when the Windows installer started the app to manage its shortcuts. */
  const started: boolean;
  export default started;
}
