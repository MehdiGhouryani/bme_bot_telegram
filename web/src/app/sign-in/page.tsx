import { SignInForm } from "@/components/sign-in-form";
import { equipmentRoute } from "@/lib/equipment-route";

export const metadata = {
  title: "ورود با تلگرام",
  description: "ورود به دستیار آموزشی StudentsBME با تأیید حساب تلگرام.",
  robots: { index: false },
};

export default async function SignInPage({ searchParams }: {
  searchParams: Promise<{ equipment_id?: string | string[] }>;
}) {
  const { equipment_id } = await searchParams;
  return <SignInForm destination={equipmentRoute("/assistant", equipment_id)} />;
}
