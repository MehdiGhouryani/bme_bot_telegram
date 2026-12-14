import type { Metadata } from "next";
import { EquipmentDetailView } from "@/components/equipment-detail";

export const metadata: Metadata = {
  title: "مشخصات تجهیز",
};

export default async function EquipmentDetailPage({
  params,
}: {
  params: Promise<{ deviceId: string }>;
}) {
  const { deviceId } = await params;
  return (
    <section className="page-section container">
      <EquipmentDetailView deviceId={deviceId} />
    </section>
  );
}
