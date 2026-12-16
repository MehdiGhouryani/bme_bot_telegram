import { catalogSuffix, readFilters, type SearchParams } from "@/lib/catalog-filters";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { EquipmentDetailView } from "@/components/equipment-detail";
import { getEquipmentDetail } from "@/lib/server-api";

type PageProps = {
  searchParams: Promise<SearchParams>;
  params: Promise<{ deviceId: string }>;
};

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { deviceId } = await params;
  const equipment = await getEquipmentDetail(deviceId).catch(() => null);
  if (!equipment) return { title: "مشخصات تجهیز" };

  const description = equipment.fields.definition?.trim().slice(0, 155)
    || `مشخصات، ساختار و نحوه عملکرد ${equipment.label} در کتابخانه تجهیزات StudentsBME.`;

  return {
    title: equipment.label,
    description,
    alternates: { canonical: `/equipment/${encodeURIComponent(deviceId)}` },
  };
}

export default async function EquipmentDetailPage({ params, searchParams }: PageProps) {
  const { deviceId } = await params;
  const equipment = await getEquipmentDetail(deviceId);
  if (!equipment) notFound();

  return (
    <section className="page-section container">
      <EquipmentDetailView equipment={equipment} backHref={"/equipment" + catalogSuffix(readFilters(await searchParams))} />
    </section>
  );
}
