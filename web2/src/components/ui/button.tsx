import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex select-none items-center justify-center gap-2 whitespace-nowrap rounded-md font-medium transition-[background-color,color,transform,box-shadow] duration-150 ease-(--ease-out) active:scale-[0.97] disabled:pointer-events-none disabled:opacity-40 [&_svg]:size-[18px] [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        primary: "bg-accent text-accent-ink hover:bg-[#d4f584] shadow-[0_0_0_1px_rgba(200,241,105,0.2),0_6px_24px_-8px_rgba(200,241,105,0.45)]",
        secondary: "bg-well text-fg hover:bg-[#1e1e23] shadow-[inset_0_0_0_1px_var(--color-line-strong)]",
        ghost: "text-fg-2 hover:bg-white/[0.06] hover:text-fg",
        claude: "bg-well text-fg hover:bg-[#1e1e23] shadow-[inset_0_0_0_1px_var(--color-line-strong)]",
        quiet: "text-fg-3 hover:text-fg",
      },
      size: {
        sm: "h-8 px-3 text-[13px] pointer-coarse:h-10",
        md: "h-10 px-4 text-[14px] pointer-coarse:h-11",
        lg: "h-12 px-5 text-[15px] rounded-lg",
        icon: "size-10 pointer-coarse:size-11",
        "icon-sm": "size-8 rounded-sm pointer-coarse:size-10 [&_svg]:size-4",
      },
    },
    defaultVariants: { variant: "secondary", size: "md" },
  },
);

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants> & { asChild?: boolean };

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(({ className, variant, size, asChild, ...props }, ref) => {
  const C = asChild ? Slot : "button";
  return <C ref={ref} className={cn(buttonVariants({ variant, size }), className)} {...props} />;
});
Button.displayName = "Button";
