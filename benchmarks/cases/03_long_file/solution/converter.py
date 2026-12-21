"""Unit conversions: one function per pair of units, and convert() to pick one by the units' names."""


def meters_to_feet(value: float) -> float | None:
    """Meters to feet."""
    if value is None:
        return None
    return round(value * 3.28084, 6)


def feet_to_meters(value: float) -> float | None:
    """Feet to meters."""
    if value is None:
        return None
    return round(value * 0.3048, 6)


def kilometers_to_miles(value: float) -> float | None:
    """Kilometers to miles."""
    if value is None:
        return None
    return round(value * 0.621371, 6)


def miles_to_kilometers(value: float) -> float | None:
    """Miles to kilometers."""
    if value is None:
        return None
    return round(value * 1.609344, 6)


def centimeters_to_inches(value: float) -> float | None:
    """Centimeters to inches."""
    if value is None:
        return None
    return round(value * 0.393701, 6)


def inches_to_centimeters(value: float) -> float | None:
    """Inches to centimeters."""
    if value is None:
        return None
    return round(value * 2.54, 6)


def kilograms_to_pounds(value: float) -> float | None:
    """Kilograms to pounds."""
    if value is None:
        return None
    return round(value * 2.204623, 6)


def pounds_to_kilograms(value: float) -> float | None:
    """Pounds to kilograms."""
    if value is None:
        return None
    return round(value * 0.453592, 6)


def liters_to_gallons(value: float) -> float | None:
    """Liters to gallons."""
    if value is None:
        return None
    return round(value * 0.264172, 6)


def gallons_to_liters(value: float) -> float | None:
    """Gallons to liters."""
    if value is None:
        return None
    return round(value * 3.785412, 6)


def milliliters_to_cups(value: float) -> float | None:
    """Milliliters to cups."""
    if value is None:
        return None
    return round(value * 0.004227, 6)


def cups_to_milliliters(value: float) -> float | None:
    """Cups to milliliters."""
    if value is None:
        return None
    return round(value * 236.588237, 6)


def milliliters_to_tablespoons(value: float) -> float | None:
    """Milliliters to tablespoons."""
    if value is None:
        return None
    return round(value * 0.067628, 6)


def tablespoons_to_milliliters(value: float) -> float | None:
    """Tablespoons to milliliters."""
    if value is None:
        return None
    return round(value * 14.786765, 6)


def convert(value: float, source: str, target: str) -> float | None:
    """The value in another unit; the same unit gives the value back. A pair of units that _TABLE does not
    have raises ValueError(f"cannot convert {source} to {target}")."""
    if source == target:
        return value
    function = _TABLE.get((source, target))
    if function is None:
        raise ValueError(f"cannot convert {source} to {target}")
    return function(value)


def milliliters_to_teaspoons(value: float) -> float | None:
    """Milliliters to teaspoons."""
    if value is None:
        return None
    return round(value * 0.202884, 6)


def teaspoons_to_milliliters(value: float) -> float | None:
    """Teaspoons to milliliters."""
    if value is None:
        return None
    return round(value * 4.928922, 6)


def liters_to_pints(value: float) -> float | None:
    """Liters to pints."""
    if value is None:
        return None
    return round(value * 2.113376, 6)


def pints_to_liters(value: float) -> float | None:
    """Pints to liters."""
    if value is None:
        return None
    return round(value * 0.473176, 6)


def kilograms_to_stones(value: float) -> float | None:
    """Kilograms to stones."""
    if value is None:
        return None
    return round(value * 0.157473, 6)


def stones_to_kilograms(value: float) -> float | None:
    """Stones to kilograms."""
    if value is None:
        return None
    return round(value * 6.350293, 6)


def hectares_to_acres(value: float) -> float | None:
    """Hectares to acres."""
    if value is None:
        return None
    return round(value * 2.471054, 6)


def acres_to_hectares(value: float) -> float | None:
    """Acres to hectares."""
    if value is None:
        return None
    return round(value * 0.404686, 6)


def bars_to_psi(value: float) -> float | None:
    """Bars to psi."""
    if value is None:
        return None
    return round(value * 14.503774, 6)


def psi_to_bars(value: float) -> float | None:
    """Psi to bars."""
    if value is None:
        return None
    return round(value * 0.0689476, 6)


def kilojoules_to_kilocalories(value: float) -> float | None:
    """Kilojoules to kilocalories."""
    if value is None:
        return None
    return round(value * 0.239006, 6)


def kilocalories_to_kilojoules(value: float) -> float | None:
    """Kilocalories to kilojoules."""
    if value is None:
        return None
    return round(value * 4.184, 6)


def knots_to_kilometers_per_hour(value: float) -> float | None:
    """Knots to kilometers per hour."""
    if value is None:
        return None
    return round(value * 1.852, 6)


def kilometers_per_hour_to_knots(value: float) -> float | None:
    """Kilometers per hour to knots."""
    if value is None:
        return None
    return round(value * 0.539957, 6)


def grams_to_ounces(value: float) -> float | None:
    """Grams to ounces: value * 0.03527396, rounded to 6 decimals; None gives None."""
    if value is None:
        return None
    return round(value * 0.03527396, 6)


def ounces_to_grams(value: float) -> float | None:
    """Ounces to grams: value * 28.349523, rounded to 6 decimals; None gives None."""
    if value is None:
        return None
    return round(value * 28.349523, 6)


_TABLE = {
    ("m", "ft"): meters_to_feet,
    ("ft", "m"): feet_to_meters,
    ("km", "mi"): kilometers_to_miles,
    ("mi", "km"): miles_to_kilometers,
    ("cm", "in"): centimeters_to_inches,
    ("in", "cm"): inches_to_centimeters,
    ("kg", "lb"): kilograms_to_pounds,
    ("lb", "kg"): pounds_to_kilograms,
    ("l", "gal"): liters_to_gallons,
    ("gal", "l"): gallons_to_liters,
    ("ml", "cup"): milliliters_to_cups,
    ("cup", "ml"): cups_to_milliliters,
    ("ml", "tbsp"): milliliters_to_tablespoons,
    ("tbsp", "ml"): tablespoons_to_milliliters,
    ("ml", "tsp"): milliliters_to_teaspoons,
    ("tsp", "ml"): teaspoons_to_milliliters,
    ("l", "pt"): liters_to_pints,
    ("pt", "l"): pints_to_liters,
    ("kg", "st"): kilograms_to_stones,
    ("st", "kg"): stones_to_kilograms,
    ("ha", "ac"): hectares_to_acres,
    ("ac", "ha"): acres_to_hectares,
    ("bar", "psi"): bars_to_psi,
    ("psi", "bar"): psi_to_bars,
    ("kj", "kcal"): kilojoules_to_kilocalories,
    ("kcal", "kj"): kilocalories_to_kilojoules,
    ("kn", "km/h"): knots_to_kilometers_per_hour,
    ("km/h", "kn"): kilometers_per_hour_to_knots,
    ("g", "oz"): grams_to_ounces,
    ("oz", "g"): ounces_to_grams,
}
