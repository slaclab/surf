-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Fixed point math functions on two's complement (signed) and
--              unsigned vectors: range constants, magnitude, saturation,
--              rounding and saturating shifts, saturating add/subtract, clamp
--              and complex magnitude approximations. All are combinational
--              and sized from their arguments, so they drop into a pipeline
--              stage or an elaboration time constant.
--
-- The arithmetic is done by the VHDL-2008 ieee.fixed_pkg (sfixed/ufixed result
-- sizing, saturation and rounding). These functions spare a numeric_std
-- datapath the conversions and add the rounding rules that package lacks.
-- Use ieee.fixed_pkg directly for what it already provides, such as real
-- conversion (to_sfixed, to_ufixed and to_real).
-------------------------------------------------------------------------------
-- This file is part of 'SLAC Firmware Standard Library'.
-- It is subject to the license terms in the LICENSE.txt file found in the
-- top-level directory of this distribution and at:
--    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
-- No part of 'SLAC Firmware Standard Library', including this file,
-- may be copied, modified, propagated, or distributed except according to
-- the terms contained in the LICENSE.txt file.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.fixed_pkg.all;
use ieee.fixed_float_types.all;

library surf;
use surf.StdRtlPkg.all;

package DspFixedPkg is

   -- Rounding modes of shiftRightRound and rescale: how a value exactly half
   -- way between two results is resolved
   type RoundModeType is (
      ROUND_TRUNC_C,                    -- toward -infinity (floor), no rounding logic
      ROUND_HALF_UP_C,                  -- ties toward +infinity
      ROUND_HALF_DOWN_C,                -- ties toward -infinity
      ROUND_HALF_AWAY_C,                -- ties away from zero (symmetric)
      ROUND_HALF_ZERO_C,                -- ties toward zero (symmetric)
      ROUND_HALF_EVEN_C,                -- ties to the even result (convergent, no bias)
      ROUND_HALF_ODD_C);                -- ties to the odd result

   -- Range of a width bit vector
   function maxSigned (width : positive) return signed;
   function minSigned (width : positive) return signed;
   function maxUnsigned (width : positive) return unsigned;

   -- Magnitude and negation
   function absMag (x : signed) return unsigned;  -- |x|, one bit wider than x
   function absMag (x : slv) return slv;
   function absSat (x : signed) return signed;    -- |x| in the width of x, the most negative value clamps
   function negSat (x : signed) return signed;    -- -x in the width of x, the most negative value clamps

   -- Saturation
   function saturate (x : signed; width : positive) return signed;  -- narrow to width bits, clamped instead of wrapped
   function saturate (x : unsigned; width : positive) return unsigned;
   function inRange (x : signed; width : positive) return boolean;  -- true if x fits in width bits without clamping
   function inRange (x : unsigned; width : positive) return boolean;

   -- Shifts
   function shiftRightRound (x : signed; n : natural; mode : RoundModeType := ROUND_HALF_UP_C) return signed;  -- x/2^n rounded, width of x
   function shiftRightRound (x : unsigned; n : natural; mode : RoundModeType := ROUND_HALF_UP_C) return unsigned;
   function shiftLeftSat (x : signed; n : natural) return signed;  -- x*2^n in the width of x, clamped
   function shiftLeftSat (x : unsigned; n : natural) return unsigned;
   function rescale (x : signed; n : natural; width : positive; mode : RoundModeType := ROUND_HALF_UP_C) return signed;  -- x/2^n rounded then clamped to width bits
   function rescale (x : unsigned; n : natural; width : positive; mode : RoundModeType := ROUND_HALF_UP_C) return unsigned;

   -- Saturating add and subtract, clamped to the width of the wider operand
   function addSat (a, b : signed) return signed;
   function subSat (a, b : signed) return signed;
   function addSat (a, b : unsigned) return unsigned;
   function subSat (a, b : unsigned) return unsigned;  -- clamped at zero

   -- Bound x to lo..hi
   function clamp (x, lo, hi : integer) return integer;
   function clamp (x, lo, hi : signed) return signed;
   function clamp (x, lo, hi : unsigned) return unsigned;

   -- Complex magnitude approximations, one bit wider than the wider input
   function magL1 (i, q : signed) return unsigned;    -- |I|+|Q|
   function magLinf (i, q : signed) return unsigned;  -- max(|I|,|Q|)

end package DspFixedPkg;

package body DspFixedPkg is

   -----------------------------------------------------------------------------
   -- Range of a width bit vector
   -----------------------------------------------------------------------------
   function maxSigned (width : positive)
      return signed is
      constant RET_C : sfixed(width-1 downto 0) := saturate(width-1, 0);
   begin
      return to_signed(RET_C, width, fixed_wrap, fixed_truncate);
   end function;

   function minSigned (width : positive)
      return signed is
   begin
      return not maxSigned(width);
   end function;

   function maxUnsigned (width : positive)
      return unsigned is
      constant RET_C : ufixed(width-1 downto 0) := saturate(width-1, 0);
   begin
      return to_unsigned(RET_C, width, fixed_wrap, fixed_truncate);
   end function;

   -----------------------------------------------------------------------------
   -- Magnitude and negation
   -----------------------------------------------------------------------------
   -- |x| of a two's complement vector. The sfixed abs returns one more bit
   -- than x, so the most negative value (for example -32768 of 16 bits) does
   -- not overflow
   function absMag (x : signed)
      return unsigned is
   begin
      return unsigned(to_slv(abs(to_sfixed(x))));
   end function;

   -- SLV variant
   function absMag (x : slv)
      return slv is
   begin
      return slv(absMag(signed(x)));
   end function;

   -- |x| kept in the width of x: the most negative value clamps to the most
   -- positive one instead of wrapping back onto itself
   function absSat (x : signed)
      return signed is
   begin
      return to_signed(abs(to_sfixed(x)), x'length, fixed_saturate, fixed_truncate);
   end function;

   -- -x kept in the width of x, the most negative value clamps
   function negSat (x : signed)
      return signed is
   begin
      return to_signed(-to_sfixed(x), x'length, fixed_saturate, fixed_truncate);
   end function;

   -----------------------------------------------------------------------------
   -- Saturation
   -----------------------------------------------------------------------------
   -- Narrow a two's complement vector to width bits, clamping to the
   -- representable range instead of wrapping
   function saturate (x : signed; width : positive)
      return signed is
   begin
      return to_signed(to_sfixed(x), width, fixed_saturate, fixed_truncate);
   end function;

   -- Unsigned variant
   function saturate (x : unsigned; width : positive)
      return unsigned is
   begin
      return to_unsigned(to_ufixed(x), width, fixed_saturate, fixed_truncate);
   end function;

   -- True when saturate(x, width) returns x unchanged: the test for an
   -- overflow flag next to a saturating datapath
   function inRange (x : signed; width : positive)
      return boolean is
   begin
      return (saturate(x, width) = x);
   end function;

   function inRange (x : unsigned; width : positive)
      return boolean is
   begin
      return (saturate(x, width) = x);
   end function;

   -----------------------------------------------------------------------------
   -- Shifts
   -----------------------------------------------------------------------------
   -- Divide a two's complement vector by 2^n, rounded to the nearest integer
   -- with the tie rule of mode (ROUND_TRUNC_C floors instead). The result has
   -- the width of x: no rounded result can exceed it once n is at least 1.
   -- The ranges do not depend on n, so n can be a signal.
   --
   -- ieee.fixed_pkg rounds by fixed_truncate (floor) or fixed_round (ties to
   -- even) only. The other tie rules add one to the floor, decided from the
   -- 1/2 bit of the quotient and the bits below it.
   function shiftRightRound (x : signed; n : natural; mode : RoundModeType := ROUND_HALF_UP_C)
      return signed is
      -- x/2^n with one more fraction bit than x has bits: once n shifts bits
      -- out below that, |x/2^n| is under one quarter and they cannot change
      -- the result
      variable q     : sfixed(x'length-1 downto -(x'length+1));
      variable ret   : sfixed(x'length downto 0);  -- one bit of headroom for the rounding carry
      variable half  : boolean;         -- q is half or more above its floor
      variable above : boolean;         -- q is more than half above its floor
      variable inc   : boolean;
   begin
      q     := shift_right(resize(to_sfixed(x), q, fixed_wrap, fixed_truncate), n);
      ret   := resize(q, ret, fixed_wrap, fixed_truncate);
      half  := (q(-1) = '1');
      above := half and (uOr(to_slv(q(-2 downto q'low))) = '1');
      case mode is
         when ROUND_TRUNC_C     => inc := false;
         when ROUND_HALF_UP_C   => inc := half;
         when ROUND_HALF_DOWN_C => inc := above;
         when ROUND_HALF_AWAY_C => inc := above or (half and (q(q'high) = '0'));
         when ROUND_HALF_ZERO_C => inc := above or (half and (q(q'high) = '1'));
         when ROUND_HALF_EVEN_C =>
            ret := resize(q, ret, fixed_wrap, fixed_round);
            inc := false;
         when ROUND_HALF_ODD_C => inc := above or (half and (ret(0) = '0'));
      end case;
      if (inc) then
         ret := resize(ret + 1, ret, fixed_wrap, fixed_truncate);
      end if;
      return to_signed(ret, x'length, fixed_wrap, fixed_truncate);
   end function;

   -- Unsigned variant: the symmetric modes behave like their positive half
   function shiftRightRound (x : unsigned; n : natural; mode : RoundModeType := ROUND_HALF_UP_C)
      return unsigned is
      variable ret : signed(x'length downto 0);
   begin
      ret := shiftRightRound(signed(resize(x, x'length+1)), n, mode);
      return unsigned(ret(x'length-1 downto 0));
   end function;

   -- Multiply by 2^n in the width of x, clamped instead of losing the top bits
   function shiftLeftSat (x : signed; n : natural)
      return signed is
   begin
      return to_signed(scalb(to_sfixed(x), n), x'length, fixed_saturate, fixed_truncate);
   end function;

   function shiftLeftSat (x : unsigned; n : natural)
      return unsigned is
   begin
      return to_unsigned(scalb(to_ufixed(x), n), x'length, fixed_saturate, fixed_truncate);
   end function;

   -- Drop n fractional bits with rounding, then clamp to width bits: the
   -- usual step from an accumulator or product back to the bus width
   function rescale (x : signed; n : natural; width : positive; mode : RoundModeType := ROUND_HALF_UP_C)
      return signed is
   begin
      return saturate(shiftRightRound(x, n, mode), width);
   end function;

   function rescale (x : unsigned; n : natural; width : positive; mode : RoundModeType := ROUND_HALF_UP_C)
      return unsigned is
   begin
      return saturate(shiftRightRound(x, n, mode), width);
   end function;

   -----------------------------------------------------------------------------
   -- Saturating add and subtract
   -----------------------------------------------------------------------------
   -- Clamped to the representable range of the wider operand instead of
   -- wrapping. The sfixed/ufixed sum and difference carry the extra bit.
   function addSat (a, b : signed)
      return signed is
      constant WIDTH_C : positive := ite(a'length > b'length, a'length, b'length);
   begin
      return to_signed(to_sfixed(a) + to_sfixed(b), WIDTH_C, fixed_saturate, fixed_truncate);
   end function;

   function subSat (a, b : signed)
      return signed is
      constant WIDTH_C : positive := ite(a'length > b'length, a'length, b'length);
   begin
      return to_signed(to_sfixed(a) - to_sfixed(b), WIDTH_C, fixed_saturate, fixed_truncate);
   end function;

   -- Unsigned variants
   function addSat (a, b : unsigned)
      return unsigned is
      constant WIDTH_C : positive := ite(a'length > b'length, a'length, b'length);
   begin
      return to_unsigned(to_ufixed(a) + to_ufixed(b), WIDTH_C, fixed_saturate, fixed_truncate);
   end function;

   -- Clamped at zero
   function subSat (a, b : unsigned)
      return unsigned is
      constant WIDTH_C : positive := ite(a'length > b'length, a'length, b'length);
   begin
      if (a > b) then
         return to_unsigned(to_ufixed(a) - to_ufixed(b), WIDTH_C, fixed_wrap, fixed_truncate);
      end if;
      return to_unsigned(0, WIDTH_C);
   end function;

   -----------------------------------------------------------------------------
   -- Clamp
   -----------------------------------------------------------------------------
   -- Bound x to the range lo to hi
   function clamp (x, lo, hi : integer)
      return integer is
   begin
      if (x < lo) then
         return lo;
      elsif (x > hi) then
         return hi;
      else
         return x;
      end if;
   end function;

   -- Vector variants, with the width of x
   function clamp (x, lo, hi : signed)
      return signed is
   begin
      if (x < lo) then
         return resize(lo, x'length);
      elsif (x > hi) then
         return resize(hi, x'length);
      else
         return resize(x, x'length);
      end if;
   end function;

   function clamp (x, lo, hi : unsigned)
      return unsigned is
   begin
      if (x < lo) then
         return resize(lo, x'length);
      elsif (x > hi) then
         return resize(hi, x'length);
      else
         return resize(x, x'length);
      end if;
   end function;

   -----------------------------------------------------------------------------
   -- Complex magnitude approximations
   -----------------------------------------------------------------------------
   -- One bit wider than the wider of i and q: |I|+|Q| overestimates |I+jQ| by
   -- up to sqrt(2)
   function magL1 (i, q : signed)
      return unsigned is
      constant WIDTH_C : positive := ite(i'length > q'length, i'length, q'length) + 1;
   begin
      return to_unsigned(to_ufixed(absMag(i)) + to_ufixed(absMag(q)), WIDTH_C, fixed_wrap, fixed_truncate);
   end function;

   -- max(|I|,|Q|) underestimates |I+jQ| by up to sqrt(2)
   function magLinf (i, q : signed)
      return unsigned is
      constant WIDTH_C : positive := ite(i'length > q'length, i'length, q'length) + 1;
      variable absI    : unsigned(WIDTH_C-1 downto 0);
      variable absQ    : unsigned(WIDTH_C-1 downto 0);
   begin
      absI := resize(absMag(i), WIDTH_C);
      absQ := resize(absMag(q), WIDTH_C);
      if (absI > absQ) then
         return absI;
      else
         return absQ;
      end if;
   end function;

end package body DspFixedPkg;
