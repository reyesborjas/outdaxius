import PhotoCredit from "../components/PhotoCredit";
import { PHOTO_CREDITS } from "../lib/photoCredits";

export default function Credits() {
  return (
    <div className="container-lg px-3 px-md-4 py-4">
      <h2 className="text-h2 mb-2">Photo credits</h2>
      <p className="text-muted">Photos from Wikimedia Commons, resized for this site.</p>
      <div className="row row-cols-1 row-cols-sm-2 row-cols-lg-3 g-4">
        {Object.entries(PHOTO_CREDITS).map(([url, credit]) => (
          <div className="col" key={url}>
            <img
              src={url}
              alt={credit.title}
              loading="lazy"
              className="w-100 rounded"
              style={{ height: 200, objectFit: "cover" }}
            />
            <div className="mt-2 text-center">{credit.title}</div>
            <PhotoCredit url={url} />
          </div>
        ))}
      </div>
    </div>
  );
}
