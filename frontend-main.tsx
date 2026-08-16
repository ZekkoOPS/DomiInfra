import React from "react";
import ReactDOM from "react-dom/client";
import { OperationsDashboard } from "./app/components/OperationsDashboard";
import "./app/globals.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <OperationsDashboard />
  </React.StrictMode>,
);
