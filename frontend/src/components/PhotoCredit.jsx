import { PHOTO_CREDITS } from "../lib/photoCredits";

// Author and licence of a photo, as its licence requires. Renders nothing for other pictures.
export default function PhotoCredit({ url }) {
  const credit = PHOTO_CREDITS[url];
  if (!credit) return null;
  return (
    <div className="small text-muted text-center mt-1">
      Photo:{" "}
      <a href={credit.source} target="_blank" rel="noreferrer" className="text-reset">
        {credit.author}
      </a>
      ,{" "}
      {credit.licenseUrl ? (
        <a href={credit.licenseUrl} target="_blank" rel="noreferrer" className="text-reset">
          {credit.license}
        </a>
      ) : (
        credit.license
      )}
    </div>
  );
}
