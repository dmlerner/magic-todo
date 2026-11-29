import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { App } from "./App";
import { PebbleProvider } from "./data/pebble";
import { StoreProvider } from "./data/store";
import { UIProvider } from "./ui-state";
import { registerServiceWorker } from "./sw-register";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <StoreProvider>
      <PebbleProvider>
        <UIProvider>
          <App />
        </UIProvider>
      </PebbleProvider>
    </StoreProvider>
  </StrictMode>,
);

registerServiceWorker();
