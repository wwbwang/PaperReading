import React from "react";
import { DataComponent, MetricCard, Section, useDataApp } from "../../data-app-public.jsx";
import { EditionContent } from "./EditionContent.jsx";

export function DashboardContent() {
  const { snapshot, queries, visible } = useDataApp();
  return <EditionContent snapshot={snapshot} queries={queries} visible={visible}
    DataComponent={DataComponent} MetricCard={MetricCard} Section={Section} />;
}
